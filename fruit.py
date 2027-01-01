"""Per-server collection and player-to-player exchanges."""
import json
import re
import secrets
import time
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from market import TradeError

ROOT = Path(__file__).resolve().parent
TIERS = {"Common": "#878787", "Uncommon": "#2ea8ca", "Epic": "#692acc",
         "Legendary": "#e430e3", "Mythical": "#e54749"}
NEXT_TIER = dict(zip(TIERS, tuple(TIERS)[1:]))
UPGRADE_COUNT = 8
DAY = 86400
ROLL_LIMIT = 5
ROLL_COST = 50_000
ROLL_WINDOW = 10
UNLIMITED_ROLL_USERS = frozenset({788414471856848916})
# Excel percentages in tenths of a percent. Rare is displayed as Epic.
TIER_WEIGHTS = {"Common": 550, "Uncommon": 250, "Epic": 120, "Legendary": 65, "Mythical": 15}


def token_value(value):
    return f"{value:,} token".replace(",", ".")


@dataclass(frozen=True)
class Fruit:
    name: str
    tier: str
    score: int
    weight: int  # hundredths of a unit from the source file


def load_catalog():
    data = json.loads((ROOT / "fruit_catalog.json").read_text(encoding="utf-8"), parse_float=Decimal)
    result = {}
    for name, spec in data.items():
        score = spec["score"]
        weight = spec["weight"] * 100
        if (spec["tier"] not in TIERS or not re.fullmatch(r"[A-Za-z0-9 -]{1,40}", name)
                or type(score) is not int or score <= 0
                or type(spec["weight"]) not in (int, Decimal) or weight <= 0 or weight != int(weight)):
            raise ValueError(f"Dữ liệu fruit không hợp lệ: {name}")
        result[name] = Fruit(name, spec["tier"], score, int(weight))
    if {f.tier for f in result.values()} != set(TIER_WEIGHTS):
        raise ValueError("Mỗi tier cần có ít nhất một fruit.")
    return result


CATALOG = load_catalog()
POOLS = {tier: {f.name: f.weight for f in CATALOG.values() if f.tier == tier} for tier in TIERS}


def weighted_choice(pool):
    ticket = secrets.randbelow(sum(pool.values()))
    for name, weight in pool.items():
        if ticket < weight:
            return name
        ticket -= weight
    raise ValueError("Bảng trọng số không hợp lệ.")


def tier_rate(tier):
    return TIER_WEIGHTS[tier] / sum(TIER_WEIGHTS.values())


def rate(name, *, within_tier=False):
    fruit = CATALOG[name]
    share = fruit.weight / sum(POOLS[fruit.tier].values())
    return share if within_tier else tier_rate(fruit.tier) * share


def parse_items(text, *, limit=5):
    """Read distinct names with optional *quantity."""
    items = {}
    for part in text.split(","):
        raw, sep, count = part.partition("*")
        key = " ".join(raw.replace("_", " ").split()).casefold()
        name = next((n for n in CATALOG if n.casefold() == key), None)
        if not name or name in items or len(items) >= limit:
            raise TradeError(f"Nhập tối đa {limit} tên khác nhau, ví dụ Rocket*2, Spin, Dragon East.")
        if sep and not re.fullmatch(r"[1-9][0-9]{0,5}", count.strip()):
            raise TradeError("Số lượng phải từ 1 đến 999999.")
        items[name] = int(count.strip()) if sep else 1
    return items


def describe(items):
    return ", ".join(f"{name} ×{qty}" for name, qty in items.items())


@dataclass(frozen=True)
class Offer:
    id: int
    guild: int
    owner: int
    give: dict
    want: dict
    expires: int


@dataclass(frozen=True)
class RollStatus:
    remaining: int | None
    reset_at: int | None = None

    @property
    def can_roll(self):
        return self.remaining is None or self.remaining > 0

    def message(self):
        if self.remaining is None:
            return f"Tài khoản này có **lượt mở không giới hạn** ({token_value(ROLL_COST)}/lượt)."
        if self.reset_at is not None:
            return (f"Bạn đã dùng hết {ROLL_LIMIT} lượt. Có lại đủ {ROLL_LIMIT} lượt "
                    f"<t:{self.reset_at}:R> (<t:{self.reset_at}:f>).")
        return (f"Còn **{self.remaining}/{ROLL_LIMIT}** lượt ({token_value(ROLL_COST)}/lượt). "
                f"Sau lượt thứ {ROLL_LIMIT}, chờ 24 giờ để nhận lại đủ lượt.")


class Collection:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS fruit_inventory(
                guild INTEGER, user INTEGER, name TEXT, qty INTEGER NOT NULL CHECK(qty>=0),
                PRIMARY KEY(guild,user,name)
            );
            CREATE TABLE IF NOT EXISTS fruit_offers(
                id INTEGER PRIMARY KEY, guild INTEGER NOT NULL, owner INTEGER NOT NULL,
                give_items TEXT NOT NULL, want_items TEXT NOT NULL,
                price INTEGER NOT NULL CHECK(price>=0), expires INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', buyer INTEGER
            );
            CREATE INDEX IF NOT EXISTS fruit_open ON fruit_offers(guild,status,expires);
            CREATE INDEX IF NOT EXISTS fruit_owner ON fruit_offers(guild,owner,status,expires);
            CREATE TABLE IF NOT EXISTS fruit_actions(
                request INTEGER PRIMARY KEY, guild INTEGER, user INTEGER,
                action TEXT, details TEXT, created INTEGER
            );
            CREATE INDEX IF NOT EXISTS fruit_roll_history
                ON fruit_actions(guild,user,created) WHERE action='roll';
            CREATE TABLE IF NOT EXISTS market_accounts (
                guild INTEGER, user INTEGER, cash INTEGER NOT NULL CHECK(cash >= 0),
                PRIMARY KEY(guild,user)
            );
            CREATE TABLE IF NOT EXISTS fruit_cash (
                request INTEGER, guild INTEGER NOT NULL, user INTEGER, delta INTEGER NOT NULL,
                PRIMARY KEY(request,user)
            );
            CREATE INDEX IF NOT EXISTS fruit_cash_owner ON fruit_cash(guild,user);
            -- Legacy sales reserved stock without debiting it. Closing them releases it once.
            UPDATE fruit_offers SET status='cancelled' WHERE status='open' AND price>0;
        """)

    def value(self, items):
        if not items or len(items) > 5:
            raise TradeError("Chọn từ 1 đến 5 loại fruit.")
        total = 0
        for name, qty in items.items():
            fruit = CATALOG.get(name)
            if not fruit or type(qty) is not int or not 1 <= qty <= 999999:
                raise TradeError("Tên hoặc số lượng fruit không hợp lệ.")
            total += fruit.score * qty
        return total

    def validate_trade(self, give, want):
        low, high = sorted((self.value(give), self.value(want)))
        if give.keys() & want.keys():
            raise TradeError("Không đặt cùng một loại fruit ở cả hai phía.")
        if high * 2 > low * 3:
            raise TradeError("Chênh lệch quá 50% giá trị bên thấp hơn.")

    def cash(self, guild, user):
        row = self.db.execute("SELECT cash FROM market_accounts WHERE guild=? AND user=?",
                              (guild, user)).fetchone()
        if not row:
            raise TradeError("Hãy mở /market menu để tạo ví trước.")
        return row[0]

    def _pay(self, request, guild, user, delta):
        balance = self.cash(guild, user)
        if balance + delta < 0:
            missing = -delta - balance
            raise TradeError(
                f"Số token để đổi 1 lần random chest common là {token_value(ROLL_COST)}, "
                f"bạn còn thiếu {token_value(missing)}."
            )
        new_balance = balance + delta
        self.db.execute("UPDATE market_accounts SET cash=? WHERE guild=? AND user=?",
                        (new_balance, guild, user))
        self.db.execute("INSERT INTO fruit_cash VALUES (?,?,?,?)", (request, guild, user, delta))
        return new_balance

    def _record(self, request, guild, user, action, details, now):
        result = self.db.execute("INSERT OR IGNORE INTO fruit_actions VALUES(?,?,?,?,?,?)",
                                 (request, guild, user, action, json.dumps(details), now))
        if not result.rowcount:
            raise TradeError("Thao tác này đã được xử lý.")

    def _credit(self, guild, user, items):
        for name, qty in items.items():
            self.db.execute("INSERT OR IGNORE INTO fruit_inventory VALUES(?,?,?,0)", (guild, user, name))
            self.db.execute("UPDATE fruit_inventory SET qty=qty+? WHERE guild=? AND user=? AND name=?",
                            (qty, guild, user, name))

    def offers(self, guild, *, owner=None, now=None):
        now = int(time.time()) if now is None else now
        query = ("SELECT id,guild,owner,give_items,want_items,expires FROM fruit_offers "
                 "WHERE guild=? AND status='open' AND price=0 AND expires>?")
        args = [guild, now]
        if owner is not None:
            query += " AND owner=?"
            args.append(owner)
        return [Offer(i, g, u, json.loads(a), json.loads(b), t)
                for i, g, u, a, b, t in self.db.execute(query + " ORDER BY id DESC", args)]

    def inventory(self, guild, user, *, now=None):
        # Reservations are derived from live offers. Expiry releases them even after downtime.
        stock = {name: [qty, 0] for name, qty in self.db.execute(
            "SELECT name,qty FROM fruit_inventory WHERE guild=? AND user=? AND qty>0", (guild, user))}
        for offer in self.offers(guild, owner=user, now=now):
            for name, qty in offer.give.items():
                stock[name][1] += qty
        return stock

    def top(self, guild, user):
        items = self.inventory(guild, user)
        keys = sorted(items, key=lambda n: (-CATALOG[n].score, n))
        return {k: items[k] for k in keys[:5]}

    def materials(self, guild, user):
        groups = {tier: {} for tier in NEXT_TIER}
        for name, (qty, trade) in self.inventory(guild, user).items():
            tier = CATALOG[name].tier
            free = qty - trade
            if tier in groups and free > 0:
                groups[tier][name] = free
        return groups

    def roll_status(self, guild, user, *, now=None):
        if user in UNLIMITED_ROLL_USERS:
            return RollStatus(None)
        # Each complete group of three starts one cooldown at its last successful roll.
        now = int(time.time()) if now is None else now
        count, last = self.db.execute(
            "SELECT COUNT(*), MAX(created) FROM fruit_actions "
            "WHERE guild=? AND user=? AND action='roll'", (guild, user)
        ).fetchone()
        used = count % ROLL_LIMIT
        if count and used == 0 and now < last + DAY:
            return RollStatus(0, last + DAY)
        return RollStatus(ROLL_LIMIT - used)

    def adjusted_tier_weights(self, guild, user):
        """Boost tier weights when any fruit F appears repeatedly in the last 10 rolls."""
        weights = dict(TIER_WEIGHTS)
        rows = self.db.execute(
            "SELECT details FROM fruit_actions WHERE guild=? AND user=? AND action='roll' "
            "ORDER BY created DESC, request DESC LIMIT ?",
            (guild, user, ROLL_WINDOW),
        ).fetchall()
        counts = Counter()
        for (raw,) in rows:
            name = json.loads(raw).get("received")
            if name in CATALOG:
                counts[name] += 1
        tier_max = {}
        for name, count in counts.items():
            if count >= 4:
                tier = CATALOG[name].tier
                tier_max[tier] = max(tier_max.get(tier, 0), count)
        for tier, count in tier_max.items():
            base = weights[tier]
            weights[tier] = base + (base * min(count - 3, 4)) // 2
        return weights

    def roll(self, guild, user, request):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            self.cash(guild, user)
            status = self.roll_status(guild, user, now=now)
            if not status.can_roll:
                raise TradeError(status.message())
            tier_weights = self.adjusted_tier_weights(guild, user)
            tier = weighted_choice(tier_weights)
            name = weighted_choice(POOLS[tier])
            self._record(request, guild, user, "roll", {"received": name, "cost": ROLL_COST}, now)
            self._pay(request, guild, user, -ROLL_COST)
            self._credit(guild, user, {name: 1})
            return name

    def check_upgrade(self, guild, user, items):
        if (not items or any(n not in CATALOG or type(q) is not int or q <= 0
                             for n, q in items.items()) or sum(items.values()) != UPGRADE_COUNT):
            raise TradeError(f"Cần đúng {UPGRADE_COUNT} fruit cùng tier.")
        tiers = {CATALOG[n].tier for n in items}
        if len(tiers) != 1:
            raise TradeError("Không thể ghép fruit khác tier.")
        tier = tiers.pop()
        if tier not in NEXT_TIER:
            raise TradeError("Mythical là tier cao nhất, không thể nâng thêm.")
        self._available(guild, user, items, int(time.time()))
        return NEXT_TIER[tier]

    def upgrade(self, guild, user, items, request):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            tier = self.check_upgrade(guild, user, items)
            target = weighted_choice(POOLS[tier])
            self._record(request, guild, user, "upgrade", {"used": items, "received": target}, int(time.time()))
            self._credit(guild, user, {n: -q for n, q in items.items()})
            self._credit(guild, user, {target: 1})
            return target

    def _available(self, guild, user, items, now):
        stock = self.inventory(guild, user, now=now)
        for name, qty in items.items():
            total, trade = stock.get(name, (0, 0))
            if qty > total - trade:
                raise TradeError(f"Bạn chỉ còn {total-trade} {name} chưa dùng để trao đổi.")

    def check_post(self, guild, user, give):
        self._available(guild, user, give, int(time.time()))

    def post(self, guild, user, give, request, *, want):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            self.validate_trade(give, want)
            self._available(guild, user, give, now)
            self._record(request, guild, user, "post", [give, want], now)
            self.db.execute("""INSERT INTO fruit_offers
                (id,guild,owner,give_items,want_items,price,expires) VALUES(?,?,?,?,?,?,?)""",
                (request, guild, user, json.dumps(give), json.dumps(want), 0, now+DAY))

    def settle(self, guild, user, offer, request, *, cancel=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            # Always resolve against current server data and the exact terms shown.
            row = self.db.execute("""SELECT owner,give_items,want_items,expires FROM fruit_offers
                WHERE id=? AND guild=? AND status='open' AND price=0 AND expires>?""",
                (offer.id, guild, now)).fetchone()
            if not row or Offer(offer.id, guild, row[0], json.loads(row[1]), json.loads(row[2]),
                                row[3]) != offer:
                raise TradeError("Tin đã hết hạn, đã đóng hoặc không thuộc server này.")
            if cancel != (user == offer.owner):
                raise TradeError("Chỉ chủ tin được gỡ tin. Bạn không thể nhận tin của chính mình.")
            self._record(request, guild, user, "cancel" if cancel else "accept", offer.id, now)
            self.db.execute("UPDATE fruit_offers SET status=?,buyer=? WHERE id=?",
                            ("cancelled" if cancel else "done", None if cancel else user, offer.id))
            if cancel:
                return
            self._available(guild, offer.owner, offer.give, now)
            self.validate_trade(offer.give, offer.want)
            self._available(guild, user, offer.want, now)
            self._credit(guild, user, {n: -q for n, q in offer.want.items()})
            self._credit(guild, offer.owner, offer.want)
            self._credit(guild, offer.owner, {n: -q for n, q in offer.give.items()})
            self._credit(guild, user, offer.give)
