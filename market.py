"""A fictional, deterministic business cycle and long-only portfolio simulation."""
import math
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

CAPITAL = 100_000
PERIOD = 60
VN = timezone(timedelta(hours=7))
# Keep historic candle timestamps and advance by one quote at each cutover.
_OLD_PERIOD = 6 * 3600
_INTERMEDIATE_PERIOD = 15 * 60
_VN_OFFSET = 7 * 3600
_CUTOVER = int(datetime(2026, 12, 30, 22, 45, tzinfo=VN).timestamp())
_FIRST_FAST = (_CUTOVER - 1 + _VN_OFFSET) // _OLD_PERIOD + 1
_MINUTE_CUTOVER = int(datetime(2027, 1, 1, 9, 40, tzinfo=VN).timestamp())
_FIRST_MINUTE = _FIRST_FAST + (_MINUTE_CUTOVER - 1 - _CUTOVER) // _INTERMEDIATE_PERIOD + 1


def quarter():
    now = int(time.time())
    if now < _CUTOVER:
        return (now + _VN_OFFSET) // _OLD_PERIOD
    if now < _MINUTE_CUTOVER:
        return _FIRST_FAST + (now - _CUTOVER) // _INTERMEDIATE_PERIOD
    return _FIRST_MINUTE + (now - _MINUTE_CUTOVER) // PERIOD


def next_report(q):
    if q + 1 < _FIRST_FAST:
        return (q + 1) * _OLD_PERIOD - _VN_OFFSET
    if q + 1 < _FIRST_MINUTE:
        return _CUTOVER + (q + 1 - _FIRST_FAST) * _INTERMEDIATE_PERIOD
    return _MINUTE_CUTOVER + (q + 1 - _FIRST_MINUTE) * PERIOD


def period_start(q):
    return datetime.fromtimestamp(next_report(q - 1), VN)


def label(q):
    return f"{period_start(q):%d/%m · %H:%M}"


@dataclass(frozen=True)
class Company:
    name: str
    industry: str
    base_eps: int
    multiple: int
    # Sensitivity to demand, energy prices, credit availability and digital demand.
    weights: tuple[int, int, int, int]
    note: str


COMPANIES = {
    "KITSUNE": Company("Kitsune", "Điện toán", 16, 24, (2, -1, 3, 5),
                   "Đơn hàng số và nguồn vốn tác động mạnh đến việc mở rộng máy chủ."),
    "DRAGON": Company("Dragon", "Điện gió", 25, 12, (1, 5, 2, 0),
                   "Giá điện tăng giúp doanh thu bán điện tăng. Dự án mới cần vốn dài hạn."),
    "VENOM": Company("Venom", "Thực phẩm", 12, 15, (2, -1, 1, 0),
                   "Nhu cầu thực phẩm khá ổn định, nhưng vận chuyển đắt hơn làm giảm lãi."),
    "CONTROL": Company("Control", "Vận tải", 30, 9, (5, -4, 2, 1),
                   "Đơn hàng tăng khi sức mua tăng. Nhiên liệu đắt làm chi phí đội lên."),
}
LEGACY_SYMBOLS = {"MAY": "KITSUNE", "GIO": "DRAGON", "LUA": "VENOM", "HAI": "CONTROL"}


@dataclass(frozen=True)
class Scenario:
    headline: str
    demand: int
    energy: int
    credit: int
    digital: int


# Levels relative to the baseline, not player actions or trade outcomes.
CYCLE = (
    Scenario("Cửa hàng nhập thêm hàng cho mùa mua sắm.", 5, 0, 2, 0),
    Scenario("Các trường học mở rộng lớp học trực tuyến.", 7, 2, 3, 10),
    Scenario("Kho vận bận rộn, giá nhiên liệu bắt đầu tăng.", 11, 7, 4, 8),
    Scenario("Thiếu nguồn cung điện đẩy chi phí sản xuất lên cao.", 8, 17, 2, 6),
    Scenario("Nguồn điện mới đi vào hoạt động, chi phí hạ nhiệt.", 9, 5, 3, 7),
    Scenario("Doanh nghiệp đầu tư mạnh vào hạ tầng số.", 12, 4, 9, 16),
    Scenario("Ngân hàng siết tín dụng, dự án mở rộng bị hoãn.", 7, 4, -4, 10),
    Scenario("Khủng hoảng tín dụng lan rộng. Tiêu dùng và đơn hàng cùng giảm.", -16, 6, -22, -12),
    Scenario("Các nhà máy giảm công suất, nhu cầu điện hạ xuống.", -14, -8, -18, -10),
    Scenario("Tín dụng phục hồi dần, doanh nghiệp bổ sung hàng tồn kho.", -7, -4, -7, -5),
    Scenario("Đơn hàng xuất khẩu trở lại, vận tải tăng chuyến.", 2, -3, -2, 0),
    Scenario("Mạng lưới bán lẻ mở thêm điểm giao hàng.", 6, 1, 2, 4),
    Scenario("Nhiều công ty chuyển dữ liệu lên đám mây.", 8, 2, 5, 14),
    Scenario("Chi phí vay tăng nhẹ, ngân sách công nghệ thu hẹp.", 4, 3, -2, 3),
    Scenario("Hàng tồn kho tăng, các cửa hàng giảm nhập hàng.", -3, 1, -3, 0),
    Scenario("Tiêu dùng ổn định, chi phí năng lượng về mức cơ sở.", 0, 0, 0, 1),
)


@dataclass(frozen=True)
class Quote:
    eps100: int  # Earnings per share in hundredths of a simulation point
    price: int


@lru_cache(maxsize=128)
def quotes(q):
    event = CYCLE[q % len(CYCLE)]
    levels = (event.demand, event.energy, event.credit, event.digital)
    result = {}
    for index, (symbol, company) in enumerate(COMPANIES.items()):
        # Each industry also has its own slower investment cycle.
        productivity = round(40 * math.sin(2 * math.pi * q / (19 + index * 4) + index))
        sensitivity = sum(w * v for w, v in zip(company.weights, levels))
        eps100 = max(100, round(company.base_eps * (1000 + 2 * sensitivity + productivity) / 10))
        result[symbol] = Quote(eps100, (eps100 * company.multiple + 50) // 100)
    return result


def change(q, symbol):
    return 100 * (quotes(q)[symbol].price / quotes(q - 1)[symbol].price - 1)


def market_state(q):
    movement = sum(change(q, symbol) for symbol in COMPANIES) / len(COMPANIES)
    if movement <= -10:
        return "CRISIS · Khủng hoảng", movement, 0xE05555
    if movement > 0:
        return "UP · Tăng", movement, 0x26B88A
    if movement < 0:
        return "DOWN · Giảm", movement, 0xE58B42
    return "Đi ngang", movement, 0x7D8CA5


@dataclass(frozen=True)
class Candle:
    period: int
    open: int
    high: int
    low: int
    close: int


@lru_cache(maxsize=256)
def candle(q, symbol):
    """Quarterly closes are game quotes. Wicks model the intraperiod range only."""
    opening = quotes(q - 1)[symbol].price
    closing = quotes(q)[symbol].price
    company = COMPANIES[symbol]
    previous = CYCLE[(q - 1) % len(CYCLE)]
    current = CYCLE[q % len(CYCLE)]
    factors = ("demand", "energy", "credit", "digital")
    impacts = [weight * (getattr(current, key) - getattr(previous, key))
               for weight, key in zip(company.weights, factors)]
    # A small baseline range expands with positive and negative sector shocks.
    # Neither these extremes nor any later quotes enter the trading engine.
    base = company.base_eps * company.multiple
    up = sum(max(0, x) for x in impacts)
    down = sum(max(0, -x) for x in impacts)
    upper = max(1, round(base * (0.012 + 0.0004 * up + 0.0001 * down)))
    lower = max(1, round(base * (0.012 + 0.0004 * down + 0.0001 * up)))
    return Candle(q, opening, max(opening, closing) + upper,
                  max(1, min(opening, closing) - lower), closing)


def candles(q, symbol):
    return tuple(candle(t, symbol) for t in range(q - 11, q + 1))


class TradeError(ValueError):
    pass


@dataclass(frozen=True)
class Order:
    guild: int
    user: int
    symbol: str
    side: str
    quantity: int
    period: int
    request: int

    @property
    def price(self):
        return quotes(self.period)[self.symbol].price

    @property
    def total(self):
        return self.price * self.quantity


@dataclass(frozen=True)
class Transfer:
    guild: int
    sender: int
    recipient: int
    amount: int
    request: int


@dataclass
class Portfolio:
    cash: int
    holdings: dict[str, tuple[int, int]]  # (shares, remaining cost basis)

    def equity(self, q):
        return self.cash + sum(qty * quotes(q)[s].price for s, (qty, _) in self.holdings.items())


class Market:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS market_accounts (
                guild INTEGER, user INTEGER, cash INTEGER NOT NULL CHECK(cash >= 0),
                PRIMARY KEY(guild,user)
            );
            CREATE TABLE IF NOT EXISTS market_positions (
                guild INTEGER, user INTEGER, symbol TEXT, shares INTEGER NOT NULL CHECK(shares > 0),
                cost INTEGER NOT NULL CHECK(cost >= 0), PRIMARY KEY(guild,user,symbol)
            );
            CREATE TABLE IF NOT EXISTS market_trades (
                request INTEGER PRIMARY KEY, guild INTEGER, user INTEGER, symbol TEXT,
                side TEXT, quantity INTEGER, price INTEGER, period INTEGER, created INTEGER
            );
            CREATE INDEX IF NOT EXISTS market_history ON market_trades(guild,user,request DESC);
            CREATE TABLE IF NOT EXISTS market_transfers (
                request INTEGER PRIMARY KEY, guild INTEGER NOT NULL,
                sender INTEGER NOT NULL, recipient INTEGER NOT NULL,
                amount INTEGER NOT NULL CHECK(amount > 0), created INTEGER NOT NULL,
                CHECK(sender <> recipient)
            );
            CREATE INDEX IF NOT EXISTS market_sent ON market_transfers(guild,sender,created DESC);
            CREATE INDEX IF NOT EXISTS market_received ON market_transfers(guild,recipient,created DESC);
            CREATE TABLE IF NOT EXISTS fruit_cash (
                request INTEGER, guild INTEGER NOT NULL, user INTEGER, delta INTEGER NOT NULL,
                PRIMARY KEY(request,user)
            );
            CREATE INDEX IF NOT EXISTS fruit_cash_owner ON fruit_cash(guild,user);
        """)
        # Rename both tables atomically without recalculating balances or purchase prices.
        renames = [(new, old) for old, new in LEGACY_SYMBOLS.items()]
        with db:
            db.executemany("UPDATE market_positions SET symbol=? WHERE symbol=?", renames)
            db.executemany("UPDATE market_trades SET symbol=? WHERE symbol=?", renames)

    def account(self, guild, user):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO market_accounts VALUES (?,?,?)",
                            (guild, user, CAPITAL))
        return self.read_account(guild, user)

    def read_account(self, guild, user):
        """Load an existing portfolio without enrolling the user in the game."""
        ids = (guild, user)
        account = self.db.execute("SELECT cash FROM market_accounts WHERE guild=? AND user=?", ids).fetchone()
        if account is None:
            raise TradeError("Hãy mở /market menu để tạo danh mục.")
        positions = self.db.execute(
            "SELECT symbol,shares,cost FROM market_positions WHERE guild=? AND user=?", ids)
        return Portfolio(account[0], {s: (qty, cost) for s, qty, cost in positions})

    def validate(self, order):
        if order.side not in ("buy", "sell") or order.symbol not in COMPANIES:
            raise TradeError("Mã cổ phiếu hoặc thao tác không hợp lệ.")
        if type(order.quantity) is not int or not 1 <= order.quantity <= 999999:
            raise TradeError("Nhập số cổ phiếu nguyên từ 1 đến 999999.")
        if order.period != quarter():
            raise TradeError("Đã sang quý mới. Hãy cập nhật giá rồi đặt lại lệnh.")
        portfolio = self.read_account(order.guild, order.user)
        owned, cost = portfolio.holdings.get(order.symbol, (0, 0))
        if order.side == "buy" and order.total > portfolio.cash:
            raise TradeError(f"Không đủ token. Với số dư hiện tại bạn mua được tối đa {portfolio.cash // order.price} cổ phiếu.")
        if order.side == "sell" and order.quantity > owned:
            raise TradeError(f"Bạn đang có {owned} cổ phiếu {order.symbol}.")
        return portfolio, owned, cost

    def execute(self, order, *, expected=None):
        # Recheck the quote and balances after acquiring the SQLite write lock.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT 1 FROM market_trades WHERE request=?", (order.request,)).fetchone():
                raise TradeError("Giao dịch này đã được ghi nhận.")
            portfolio, owned, cost = self.validate(order)
            if expected is not None and expected != portfolio:
                raise TradeError("Danh mục đã thay đổi ở cửa sổ khác. Hãy xem lại rồi đặt lệnh mới.")
            ids = (order.guild, order.user)
            if order.side == "buy":
                remaining = owned + order.quantity
                cost += order.total
                cash = portfolio.cash - order.total
            else:
                remaining = owned - order.quantity
                cost = (cost * remaining + owned // 2) // owned
                cash = portfolio.cash + order.total
            self.db.execute("UPDATE market_accounts SET cash=? WHERE guild=? AND user=?", (cash, *ids))
            if remaining:
                self.db.execute("INSERT OR REPLACE INTO market_positions VALUES (?,?,?,?,?)",
                                (*ids, order.symbol, remaining, cost))
            else:
                self.db.execute("DELETE FROM market_positions WHERE guild=? AND user=? AND symbol=?",
                                (*ids, order.symbol))
            self.db.execute("INSERT INTO market_trades VALUES (?,?,?,?,?,?,?,?,?)",
                            (order.request, *ids, order.symbol, order.side, order.quantity,
                             order.price, order.period, int(time.time())))
        return cash

    def preview_transfer(self, tx):
        if tx.sender == tx.recipient:
            raise TradeError("Bạn không thể chuyển token cho chính mình.")
        if type(tx.amount) is not int or tx.amount <= 0:
            raise TradeError("Số token phải là số nguyên dương.")
        balances = dict(self.db.execute(
            "SELECT user,cash FROM market_accounts WHERE guild=? AND user IN (?,?)",
            (tx.guild, tx.sender, tx.recipient)))
        if tx.sender not in balances:
            raise TradeError("Hãy mở /market menu trước khi chuyển token.")
        if tx.recipient not in balances:
            raise TradeError("Người nhận cần mở /market menu trong server này trước khi nhận token.")
        if tx.amount > balances[tx.sender]:
            raise TradeError("Không đủ token. Bạn chỉ có thể chuyển token có sẵn trong ví.")
        if balances[tx.recipient] + tx.amount > 2**63 - 1:
            raise TradeError("Số dư người nhận sẽ vượt giới hạn lưu trữ.")
        return balances[tx.sender]

    def transfer(self, tx, *, expected):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT 1 FROM market_transfers WHERE request=?", (tx.request,)).fetchone():
                raise TradeError("Lần chuyển này đã được ghi nhận.")
            cash = self.preview_transfer(tx)
            if cash != expected:
                raise TradeError("Số dư đã thay đổi. Hãy nhập lại /market pay để kiểm tra.")
            self.db.executemany("UPDATE market_accounts SET cash=cash+? WHERE guild=? AND user=?",
                                [(-tx.amount, tx.guild, tx.sender), (tx.amount, tx.guild, tx.recipient)])
            self.db.execute("INSERT INTO market_transfers VALUES (?,?,?,?,?,?)",
                            (tx.request, tx.guild, tx.sender, tx.recipient, tx.amount, int(time.time())))
        return cash - tx.amount

    def transfers(self, guild, user):
        return self.db.execute(
            "SELECT sender,recipient,amount,created FROM market_transfers "
            "WHERE guild=? AND (sender=? OR recipient=?) ORDER BY created DESC, request DESC LIMIT 10",
            (guild, user, user)).fetchall()

    def net_transfers(self, guild, user):
        return self.db.execute(
            "SELECT COALESCE(SUM(CASE WHEN recipient=? THEN amount ELSE -amount END),0) "
            "FROM market_transfers WHERE guild=? AND (sender=? OR recipient=?)",
            (user, guild, user, user)).fetchone()[0]

    def fruit_flow(self, guild, user):
        return self.db.execute("SELECT COALESCE(SUM(delta),0) FROM fruit_cash WHERE guild=? AND user=?",
                               (guild, user)).fetchone()[0]

    def history(self, guild, user):
        return self.db.execute(
            "SELECT side,symbol,quantity,price,created FROM market_trades "
            "WHERE guild=? AND user=? ORDER BY request DESC LIMIT 10", (guild, user)).fetchall()

    def ranking(self, guild, q):
        totals = dict(self.db.execute("SELECT user,cash FROM market_accounts WHERE guild=?", (guild,)))
        for user, symbol, qty in self.db.execute(
                "SELECT user,symbol,shares FROM market_positions WHERE guild=?", (guild,)):
            totals[user] += qty * quotes(q)[symbol].price
        return sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
