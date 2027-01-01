"""Per-server collection and player-to-player exchanges."""
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from market import TradeError

ROOT = Path(__file__).resolve().parent
TIERS = {"Common": "#878787", "Uncommon": "#2ea8ca", "Epic": "#692acc",
         "Legendary": "#e430e3", "Mythical": "#e54749"}
NEXT_TIER = dict(zip(TIERS, tuple(TIERS)[1:]))
UPGRADE_COUNT = 8
MAX_MONEY = 2**63 - 1
DAY = 86400


def money(value):
    if value is None:
        return "Chưa có giá"
    return "$" + f"{value:,}".replace(",", ".")


@dataclass(frozen=True)
class Fruit:
    name: str
    tier: str
    price: int | None


def load_catalog():
    data = json.loads((ROOT / "fruit_catalog.json").read_text(encoding="utf-8"))
    result = {}
    for name, spec in data.items():
        price = spec["price"]
        if (spec["tier"] not in TIERS or not re.fullmatch(r"[A-Za-z0-9 -]{1,40}", name)
                or (price is not None and (type(price) is not int or not 0 < price <= MAX_MONEY))):
            raise ValueError(f"Dữ liệu fruit không hợp lệ: {name}")
        result[name] = Fruit(name, spec["tier"], price)
    return result


CATALOG = load_catalog()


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
    price: int
    expires: int

    @property
    def kind(self):
        return "trade" if self.want else "ah"


class Collection:
    def __init__(self, db, catalog=None):
        self.db = db
        self.catalog = CATALOG if catalog is None else catalog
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
        """)

    def value(self, items):
        if not items or len(items) > 5:
            raise TradeError("Chọn từ 1 đến 5 loại fruit.")
        total = 0
        for name, qty in items.items():
            fruit = self.catalog.get(name)
            if not fruit or type(qty) is not int or not 1 <= qty <= 999999:
                raise TradeError("Tên hoặc số lượng fruit không hợp lệ.")
            if fruit.price is None:
                raise TradeError(f"{name} chưa có giá.")
            total += fruit.price * qty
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
        balance = self.cash(guild, user) + delta
        if balance < 0:
            raise TradeError("Ví Market không đủ $.")
        if balance > MAX_MONEY:
            raise TradeError("Ví người nhận vượt giới hạn.")
        self.db.execute("UPDATE market_accounts SET cash=? WHERE guild=? AND user=?",
                        (balance, guild, user))
        self.db.execute("INSERT INTO fruit_cash VALUES (?,?,?,?)", (request, guild, user, delta))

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

    def offers(self, guild, kind, *, owner=None, now=None):
        now = int(time.time()) if now is None else now
        query = ("SELECT id,guild,owner,give_items,want_items,price,expires FROM fruit_offers "
                 "WHERE guild=? AND status='open' AND expires>?")
        args = [guild, now]
        if owner is not None:
            query += " AND owner=?"
            args.append(owner)
        if kind:
            query += " AND price=0" if kind == "trade" else " AND price>0"
        return [Offer(i, g, u, json.loads(a), json.loads(b), p, t)
                for i, g, u, a, b, p, t in self.db.execute(query + " ORDER BY id DESC", args)]

    def inventory(self, guild, user, *, now=None):
        # Reservations are derived from live offers. Expiry releases them even after downtime.
        stock = {name: [qty, 0, 0] for name, qty in self.db.execute(
            "SELECT name,qty FROM fruit_inventory WHERE guild=? AND user=? AND qty>0", (guild, user))}
        for offer in self.offers(guild, None, owner=user, now=now):
            for name, qty in offer.give.items():
                stock[name][1 if offer.price else 2] += qty
        return stock

    def top(self, guild, user):
        items = self.inventory(guild, user)
        keys = sorted(items, key=lambda n: (-(self.catalog[n].price or 0), n))
        return {k: items[k] for k in keys[:5]}

    def materials(self, guild, user):
        groups = {tier: {} for tier in NEXT_TIER}
        for name, (qty, sale, trade) in self.inventory(guild, user).items():
            tier = self.catalog[name].tier
            free = qty - sale - trade
            if tier in groups and free > 0:
                groups[tier][name] = free
        return groups

    def check_upgrade(self, guild, user, items, target):
        if (not items or any(n not in self.catalog or type(q) is not int or q <= 0
                             for n, q in items.items()) or sum(items.values()) != UPGRADE_COUNT):
            raise TradeError(f"Cần đúng {UPGRADE_COUNT} fruit cùng tier.")
        tiers = {self.catalog[n].tier for n in items}
        if len(tiers) != 1:
            raise TradeError("Không thể ghép fruit khác tier.")
        tier = tiers.pop()
        if tier not in NEXT_TIER:
            raise TradeError("Mythical là tier cao nhất, không thể nâng thêm.")
        if target not in self.catalog or self.catalog[target].tier != NEXT_TIER[tier]:
            raise TradeError(f"Chỉ có thể nâng {tier} lên {NEXT_TIER[tier]}.")
        self._available(guild, user, items, int(time.time()))

    def upgrade(self, guild, user, items, target, request):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.check_upgrade(guild, user, items, target)
            self._record(request, guild, user, "upgrade", {"used": items, "received": target}, int(time.time()))
            self._credit(guild, user, {n: -q for n, q in items.items()})
            self._credit(guild, user, {target: 1})

    def _available(self, guild, user, items, now):
        stock = self.inventory(guild, user, now=now)
        for name, qty in items.items():
            total, sale, trade = stock.get(name, (0, 0, 0))
            if qty > total - sale - trade:
                raise TradeError(f"Bạn chỉ còn {total-sale-trade} {name} chưa rao bán hoặc trao đổi.")

    def check_post(self, guild, user, give):
        self.cash(guild, user)
        self._available(guild, user, give, int(time.time()))

    def post(self, guild, user, give, request, *, price=None, want=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            self.cash(guild, user)
            if want is not None:
                if price is not None:
                    raise TradeError("Trao đổi chỉ nhận fruit.")
                self.validate_trade(give, want)
            else:
                self.value(give)
                if len(give) != 1 or type(price) is not int or not 0 < price <= MAX_MONEY:
                    raise TradeError("Chọn một loại fruit và giá bán nguyên dương.")
            self._available(guild, user, give, now)
            self._record(request, guild, user, "post", [give, want, price], now)
            self.db.execute("""INSERT INTO fruit_offers
                (id,guild,owner,give_items,want_items,price,expires) VALUES(?,?,?,?,?,?,?)""",
                (request, guild, user, json.dumps(give), json.dumps(want or {}), price or 0, now+DAY))

    def settle(self, guild, user, offer, request, *, cancel=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            # Always resolve against current server data and the exact terms shown.
            row = self.db.execute("""SELECT owner,give_items,want_items,price,expires FROM fruit_offers
                WHERE id=? AND guild=? AND status='open' AND expires>?""",
                (offer.id, guild, now)).fetchone()
            if not row or Offer(offer.id, guild, row[0], json.loads(row[1]), json.loads(row[2]),
                                row[3], row[4]) != offer:
                raise TradeError("Tin đã hết hạn, đã đóng hoặc không thuộc server này.")
            if cancel != (user == offer.owner):
                raise TradeError("Chỉ chủ tin được gỡ tin. Bạn không thể nhận tin của chính mình.")
            self._record(request, guild, user, "cancel" if cancel else "accept", offer.id, now)
            self.db.execute("UPDATE fruit_offers SET status=?,buyer=? WHERE id=?",
                            ("cancelled" if cancel else "done", None if cancel else user, offer.id))
            if cancel:
                return
            self.cash(guild, user)
            self._available(guild, offer.owner, offer.give, now)
            if offer.want:
                self.validate_trade(offer.give, offer.want)
                self._available(guild, user, offer.want, now)
                self._credit(guild, user, {n: -q for n, q in offer.want.items()})
                self._credit(guild, offer.owner, offer.want)
            else:
                self._pay(request, guild, user, -offer.price)
                self._pay(request, guild, offer.owner, offer.price)
            self._credit(guild, offer.owner, {n: -q for n, q in offer.give.items()})
            self._credit(guild, user, offer.give)
