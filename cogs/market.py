import asyncio
import logging
import sqlite3
from io import BytesIO

import discord
from discord import app_commands
from discord.ext import commands

from cogs.access import allowed
from market import (CAPITAL, COMPANIES, CYCLE, PERIOD, Market, Order, TradeError, Transfer, candles,
                    change, label, market_state, next_report, quarter, quotes)
from market_chart import chart_png

log = logging.getLogger(__name__)

PAGES = {"board": "Bảng giá", "reports": "Báo cáo", "portfolio": "Danh mục",
         "history": "Giao dịch", "ranking": "Xếp hạng"}
ACTIONS = {"buy": "Mua", "sell": "Bán"}


def points(value):
    return f"{value:,}".replace(",", ".")


def amount(value):
    return f"{value:+,}".replace(",", ".")


def add_ranking(embed, engine, guild, user, q):
    rows = []
    previous = None
    for index, (uid, total) in enumerate(engine.ranking(guild, q), 1):
        if total != previous:
            rank = index
        previous = total
        if index <= 10 or uid == user:
            rows.append(f"`#{rank:02d}`  <@{uid}>  ·  **{points(total)}**" + ("  ← bạn" if uid == user else ""))
    embed.add_field(name="Tổng tài sản trong server • Top 10 và bạn",
                    value="\n".join(rows) or "Chưa có người chơi. Mở /market menu để tham gia.", inline=False)


def add_balances(embed, cash, equity):
    embed.add_field(name="token", value=points(cash))
    embed.add_field(name="Giá trị cổ phiếu", value=points(equity - cash))
    embed.add_field(name="Tổng tài sản", value=f"**{points(equity)}**")


def profile_embed(engine, guild, member, q):
    account = engine.read_account(guild, member.id)
    equity = account.equity(q)
    net = engine.net_transfers(guild, member.id)
    profit = equity - CAPITAL - net - engine.fruit_flow(guild, member.id)
    ranking = engine.ranking(guild, q)
    rank = 1 + sum(total > equity for _, total in ranking)
    embed = discord.Embed(title="Hồ sơ Market", colour=0x5865F2,
                          description=f"Hạng **#{rank}** trong {len(ranking)} người chơi trên server")
    embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
    add_balances(embed, account.cash, equity)

    prices = quotes(q)
    rows = []
    for code, company in COMPANIES.items():
        qty, _ = account.holdings.get(code, (0, 0))
        value = qty * prices[code].price
        rows.append(f"**{code}** · {company.industry} — **{points(qty)} cổ phiếu** · {points(value)} token")
    embed.add_field(name="Số lượng và giá trị theo công ty", value="\n".join(rows), inline=False)
    embed.add_field(name="Lãi/lỗ đầu tư", value=f"**{amount(profit)} token**")
    embed.add_field(name="Token nhận trừ token chuyển", value=amount(net))
    embed.set_footer(text=f"Giá đầu phiên {label(q)} (giờ Việt Nam) • Lãi/lỗ đã loại trừ chuyển token và mở Common Chest")
    return embed


def render(account, engine, guild, user, q, symbol, page, notice=""):
    state, movement, color = market_state(q)
    prices = quotes(q)
    news = CYCLE[q % len(CYCLE)]
    equity = account.equity(q)
    owned, _ = account.holdings.get(symbol, (0, 0))
    embed = discord.Embed(title=f"Wingsbeat  /  {PAGES[page]}  ·  {label(q)}", colour=color)
    if notice:
        embed.add_field(name="Thông báo", value=notice, inline=False)
    if page == "board":
        embed.add_field(name=f"{state}  {movement:+.2f}%", value=news.headline, inline=False)
    elif page == "reports":
        company = COMPANIES[symbol]
        quote = prices[symbol]
        embed.add_field(name=f"{company.name} · {company.industry}",
                        value=f"{news.headline}\n{company.note}", inline=False)
        embed.add_field(name="So với mức cơ sở",
                        value=f"Sức mua **{news.demand:+d}**  ·  Giá năng lượng **{news.energy:+d}**\n"
                              f"Tín dụng **{news.credit:+d}**  ·  Nhu cầu số **{news.digital:+d}**", inline=False)
        embed.add_field(name="Cách tính giá trong game",
                        value=f"Lợi nhuận mỗi cổ phiếu {quote.eps100/100:.2f} × hệ số {company.multiple} "
                              f"≈ **{quote.price} token**. Lợi nhuận thay đổi theo kinh tế và năng suất ngành.",
                        inline=False)
    elif page == "portfolio":
        rows = []
        for code, (qty, cost) in sorted(account.holdings.items()):
            value = qty * prices[code].price
            rows.append(f"**{code}** · {points(qty)} cổ phiếu · Giá vốn TB {cost/qty:.2f}\n"
                        f"Trị giá {points(value)} · Lãi/lỗ chưa bán {amount(value-cost)}")
        embed.add_field(name="Cổ phiếu đang nắm giữ",
                        value="\n\n".join(rows) or "Chưa sở hữu cổ phiếu. Chọn một công ty để tìm hiểu.",
                        inline=False)
        net = engine.net_transfers(guild, user)
        embed.add_field(name="Biến động tài sản",
                        value=f"Vốn ban đầu {points(CAPITAL)} · Nhận trừ chuyển {amount(net)}\n"
                              f"Lãi/lỗ đầu tư **{amount(equity - CAPITAL - net - engine.fruit_flow(guild, user))} token**", inline=False)
    elif page == "history":
        rows = [f"<t:{ts}:f> · {ACTIONS[side]} **{points(qty)} {code}** × {price} = {points(qty*price)}"
                for side, code, qty, price, ts in engine.history(guild, user)]
        embed.add_field(name="10 lần mua bán gần nhất", value="\n".join(rows) or "Chưa có giao dịch.", inline=False)
        transfers = [
            f"<t:{ts}:f> · " + (f"Chuyển cho <@{recipient}> · **{amount(-value)}**" if sender == user
                               else f"Nhận từ <@{sender}> · **{amount(value)}**")
            for sender, recipient, value, ts in engine.transfers(guild, user)
        ]
        embed.add_field(name="10 lần chuyển hoặc nhận gần nhất",
                        value="\n".join(transfers) or "Chưa chuyển hoặc nhận token.", inline=False)
    elif page == "ranking":
        add_ranking(embed, engine, guild, user, q)
    add_balances(embed, account.cash, equity)
    embed.add_field(name=f"{symbol}  ·  {prices[symbol].price} token/cổ phiếu  ·  {change(q, symbol):+.2f}%",
                    value=f"Đang giữ **{points(owned)}**  ·  Báo cáo mới <t:{next_report(q)}:R>", inline=False)
    if page == "board":
        embed.set_footer(text="Chọn công ty để xem nến chi tiết • Mỗi mã có thang giá riêng")
    elif page == "reports":
        embed.set_footer(text="Râu nến mô phỏng • Nét đứt là giá hiện tại • Chọn quý để xem giá lịch sử")
    else:
        embed.set_footer(text=f"Mô phỏng hư cấu • 1 quý = {PERIOD // 60} phút • Mở lại /market menu sau 10 phút không thao tác")
    return embed


async def authorized(i, guild, owner):
    if i.guild_id == guild and i.user.id == owner and allowed(i, "market"):
        return True
    await i.response.send_message("Bạn không có quyền dùng bảng này.", ephemeral=True)
    return False


class Panel(discord.ui.View):
    def __init__(self, engine, guild, owner, *, timeout=600):
        super().__init__(timeout=timeout)
        self.engine, self.guild, self.owner = engine, guild, owner

    async def interaction_check(self, i):
        return not self.is_finished() and await authorized(i, self.guild, self.owner)

    async def replace(self, i, page, symbol, notice="", *, period=None):
        view = Dashboard(self.engine, self.guild, self.owner, page, symbol, notice, period=period)
        embed, files = await view.presentation(i)
        self.stop()
        await i.response.edit_message(embed=embed, view=view, attachments=files,
                                      allowed_mentions=discord.AllowedMentions.none())

    async def on_error(self, interaction, error, item):
        await super().on_error(interaction, error, item)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Hãy mở lại /market menu và xem Giao dịch để kiểm tra trạng thái.", ephemeral=True)


def help_embed(group):
    embed = discord.Embed(
        title="Wingsbeat Market • Hướng dẫn",
        description=f"Bạn bắt đầu với **{points(CAPITAL)} token mô phỏng**. "
                    "Tổng tài sản bằng token còn lại cộng giá trị cổ phiếu đang giữ.",
        colour=0x5865F2,
    )
    embed.add_field(name="Lệnh trong game", inline=False, value="\n".join(
        f"`/{cmd.qualified_name}` — {cmd.description}" for cmd in group.commands
    ))
    embed.add_field(name="Các nút trong menu", inline=False, value=(
        "**Bảng giá** — Tin kinh tế và biểu đồ nến Nhật 12 quý.\n"
        "**Báo cáo** — Chọn công ty để xem lợi nhuận và cách tính giá.\n"
        "**Danh mục** — Số cổ phiếu, giá vốn và lãi lỗ.\n"
        "**Giao dịch** — 10 lần mua bán và 10 lần chuyển hoặc nhận token gần nhất.\n"
        "**Xếp hạng** — Top 10 của server và vị trí của bạn.\n"
        "**Cập nhật** — Lấy giá mới. **Đóng** — Thoát mà vẫn giữ danh mục."
    ))
    embed.add_field(name="Chuyển token", inline=False, value=(
        "Cả hai cần mở `/market menu` ít nhất một lần trong cùng server. "
        "Gõ `/market pay`, chọn người nhận và nhập số token muốn chuyển. "
        "Nếu bỏ trống số token, bot sẽ mở ô nhập. Kiểm tra người nhận và số dư rồi nhấn "
        "**Xác nhận** trong 2 phút. Điểm chuyển và nhận không tính vào lãi/lỗ đầu tư."
    ))
    embed.add_field(name="Cách đọc nến Nhật", inline=False, value=(
        "Mỗi nến là một quý. Xanh lục là tăng, đỏ là giảm, vàng là không đổi. "
        "Thân nến nối giá quý trước (mở) với giá quý này (đóng). "
        "Râu trên và dưới mô phỏng biên độ theo các yếu tố kinh tế. "
        "Chọn công ty → **Báo cáo** → chọn quý để xem từng nến. "
        "Mua và bán luôn dùng giá hiện tại ở đường nét đứt."
    ))
    embed.add_field(name="Mua và bán", inline=False, value=(
        "Chọn công ty → **Mua** hoặc **Bán** → nhập số cổ phiếu nguyên dương. "
        "Kiểm tra tổng token rồi nhấn **Xác nhận** hoặc **Hủy**. "
        "Chỉ được mua trong số dư và bán số cổ phiếu đang giữ.\n"
        "Xác nhận trước khi sang phút mới. Nếu đổi quý hoặc danh mục thay đổi, hãy đặt lại lệnh."
    ))
    embed.add_field(name="Mã công ty", inline=False, value=" · ".join(
        f"**{code}** ({firm.industry})" for code, firm in COMPANIES.items()
    ))
    embed.add_field(name="Nhịp thị trường", inline=False, value=(
        f"Mỗi quý kéo dài {PERIOD // 60} phút. Giá đổi vào giây 00 của mỗi phút theo giờ Việt Nam. "
        "Nhấn **Cập nhật** hoặc mở lại `/market menu` để xem giá mới. "
        "**UP** là tăng, **DOWN** là giảm, **CRISIS** là giảm từ 10% trở lên trên toàn thị trường."
    ))
    embed.set_footer(text="Điểm không quy đổi • Bảng xếp hạng hiển thị tên và tổng tài sản trong server")
    return embed


class MarketHelp(Panel):
    @discord.ui.button(label="Mở game", style=discord.ButtonStyle.primary)
    async def open_game(self, i, button):
        await self.replace(i, "board", "KITSUNE")


class Dashboard(Panel):
    def __init__(self, engine, guild, owner, page="board", symbol="KITSUNE", notice="", *, period=None):
        super().__init__(engine, guild, owner)
        self.page, self.symbol, self.q = page, symbol, quarter()
        self.focus = 11
        if page == "reports":
            if period is not None and self.q - 11 <= period <= self.q:
                self.focus = period - (self.q - 11)
            self.inspect_candle.options = [
                discord.SelectOption(
                    label=f"{label(bar.period)}" + (" • Hiện tại" if bar.period == self.q else ""),
                    value=str(bar.period), default=index == self.focus,
                    description=f"Mở {bar.open} · Cao {bar.high} · Thấp {bar.low} · Đóng {bar.close}",
                )
                for index, bar in reversed(list(enumerate(candles(self.q, symbol))))
            ]
        else:
            self.remove_item(self.inspect_candle)
        portfolio = engine.account(guild, owner)
        self.embed = render(portfolio, engine, guild, owner, self.q, symbol, page, notice)
        self.company.options = [
            discord.SelectOption(label=code, value=code,
                                 description=f"{firm.industry} · {quotes(self.q)[code].price} token/cổ phiếu",
                                 default=symbol == code)
            for code, firm in COMPANIES.items()
        ]
        self.buy.label = f"Mua {symbol}"
        self.sell.label = f"Bán {symbol}"
        self.buy.disabled = portfolio.cash < quotes(self.q)[symbol].price
        self.sell.disabled = symbol not in portfolio.holdings
        for key in PAGES:
            getattr(self, key).style = (discord.ButtonStyle.primary if page == key
                                        else discord.ButtonStyle.secondary)

    def chart_text(self):
        if self.page == "board":
            return "\n".join(f"{code}   {quote.price} token   {change(self.q, code):+.2f}%"
                             for code, quote in quotes(self.q).items())
        bar = candles(self.q, self.symbol)[self.focus]
        return (f"{self.symbol} · {label(bar.period)}\nMở {bar.open} · Cao {bar.high} · "
                f"Thấp {bar.low} · Đóng {bar.close} (râu nến mô phỏng)")

    async def presentation(self, interaction):
        """Return fresh upload objects. Only immutable chart bytes are shared."""
        if self.page not in ("board", "reports"):
            return self.embed, []
        embed = self.embed.copy()
        summary = self.chart_text()
        if interaction.app_permissions.attach_files:
            try:
                data = await asyncio.to_thread(chart_png, self.q, self.symbol, self.page, self.focus)
                filename = f"market-{self.page}-{self.symbol}-{self.q}-{self.focus}.png"
                upload = discord.File(BytesIO(data), filename=filename, description=summary)
                embed.set_image(url=f"attachment://{filename}")
                return embed, [upload]
            except OSError:
                log.exception("Không vẽ được biểu đồ nến")
                reason = "Không tải được biểu đồ. Bot đang hiển thị giá dạng chữ."
        else:
            reason = "Cấp quyền Attach Files cho Wingsbeat trong kênh này để xem biểu đồ nến."
        embed.add_field(name="Thông tin giá", value=summary, inline=False)
        embed.set_footer(text=reason)
        return embed, []

    @discord.ui.select(placeholder="Chọn công ty", row=0)
    async def company(self, i, menu):
        await self.replace(i, "reports", menu.values[0])

    @discord.ui.select(placeholder="Xem nến theo quý", row=3)
    async def inspect_candle(self, i, menu):
        await self.replace(i, "reports", self.symbol, period=int(menu.values[0]))

    @discord.ui.button(label=PAGES["board"], row=1)
    async def board(self, i, button):
        await self.replace(i, "board", self.symbol)

    @discord.ui.button(label=PAGES["reports"], row=1)
    async def reports(self, i, button):
        await self.replace(i, "reports", self.symbol)

    @discord.ui.button(label=PAGES["portfolio"], row=1)
    async def portfolio(self, i, button):
        await self.replace(i, "portfolio", self.symbol)

    @discord.ui.button(label=PAGES["history"], row=1)
    async def history(self, i, button):
        await self.replace(i, "history", self.symbol)

    @discord.ui.button(label=PAGES["ranking"], row=1)
    async def ranking(self, i, button):
        await self.replace(i, "ranking", self.symbol)

    @discord.ui.button(label="Mua", style=discord.ButtonStyle.success, row=2)
    async def buy(self, i, button):
        await i.response.send_modal(TradeForm(self, "buy"))

    @discord.ui.button(label="Bán", style=discord.ButtonStyle.danger, row=2)
    async def sell(self, i, button):
        await i.response.send_modal(TradeForm(self, "sell"))

    @discord.ui.button(label="Cập nhật", row=2)
    async def refresh(self, i, button):
        await self.replace(i, self.page, self.symbol)

    @discord.ui.button(label="Trợ giúp", row=2)
    async def guide(self, i, button):
        group = i.client.tree.get_command("market", guild=i.guild)
        await i.response.send_message(embed=help_embed(group), ephemeral=True)

    @discord.ui.button(label="Đóng", row=2)
    async def close_panel(self, i, button):
        self.stop()
        await i.response.edit_message(content="Đã đóng bảng. Gõ /market menu để trở lại.",
                                      embed=None, view=None, attachments=[])


class TradeForm(discord.ui.Modal):
    def __init__(self, panel, side):
        super().__init__(title=f"{ACTIONS[side]} cổ phiếu {panel.symbol}", timeout=180)
        self.panel, self.side = panel, side
        self.quantity = discord.ui.TextInput(placeholder="Ví dụ 10", min_length=1, max_length=6)
        self.add_item(discord.ui.Label(text="Số cổ phiếu",
                      description=f"Đơn giá {quotes(panel.q)[panel.symbol].price} token. Bạn sẽ xem lại trước khi xác nhận.",
                      component=self.quantity))

    async def on_submit(self, i):
        p = self.panel
        if not await authorized(i, p.guild, p.owner):
            return
        if p.is_finished():
            await i.response.send_message("Bảng đã thay đổi. Hãy mở lại /market menu.", ephemeral=True)
            return
        raw = self.quantity.value.strip()
        if not raw.isascii() or not raw.isdecimal():
            await i.response.send_message("Số cổ phiếu phải là số nguyên dương.", ephemeral=True)
            return
        order = Order(p.guild, p.owner, p.symbol, self.side, int(raw), p.q, i.id)
        try:
            portfolio, owned, _ = p.engine.validate(order)
        except TradeError as exc:
            await p.replace(i, p.page, p.symbol, str(exc))
            return
        direction = 1 if order.side == "buy" else -1
        embed = discord.Embed(title=f"Kiểm tra lệnh • {ACTIONS[self.side]} {p.symbol}",
                              description=f"{points(order.quantity)} cổ phiếu × {order.price} token"
                                          f" = **{points(order.total)} token**", colour=0x5865F2)
        embed.add_field(name="token", value=f"{points(portfolio.cash)} → "
                        f"{points(portfolio.cash - direction * order.total)}")
        embed.add_field(name="Số cổ phiếu", value=f"{owned} → {owned + direction * order.quantity}")
        embed.add_field(name="Xác nhận trước khi đổi giá", value=f"<t:{next_report(p.q)}:R>")
        embed.set_footer(text="Chưa ghi giao dịch • Lệnh hết hiệu lực khi sang quý mới")
        p.stop()
        await i.response.edit_message(embed=embed, view=Confirmation(p.engine, order, portfolio), attachments=[])


class Confirmation(Panel):
    def __init__(self, engine, order, portfolio):
        super().__init__(engine, order.guild, order.user, timeout=120)
        self.order = order
        self.preview = portfolio

    @discord.ui.button(label="Xác nhận", style=discord.ButtonStyle.success)
    async def confirm(self, i, button):
        o = self.order
        try:
            self.engine.execute(o, expected=self.preview)
            notice = f"Đã {ACTIONS[o.side].lower()} {points(o.quantity)} {o.symbol} với tổng giá trị {points(o.total)} token."
        except TradeError as exc:
            notice = str(exc)
        await self.replace(i, "portfolio", o.symbol, notice)

    @discord.ui.button(label="Hủy")
    async def cancel(self, i, button):
        await self.replace(i, "board", self.order.symbol, "Đã hủy lệnh.")


async def review_payment(i, engine, recipient, value):
    tx = Transfer(i.guild_id, i.user.id, recipient, value, i.id)
    try:
        cash = engine.preview_transfer(tx)
    except TradeError as exc:
        await i.response.send_message(str(exc), ephemeral=True)
        return
    embed = discord.Embed(title="Xác nhận chuyển token", colour=0x5865F2,
                          description=f"Chuyển **{points(value)} token** cho <@{recipient}>")
    embed.add_field(name="Số dư token sau khi chuyển", value=f"{points(cash)} → **{points(cash-value)}**")
    embed.set_footer(text="Chưa chuyển token • Xác nhận trong 2 phút")
    await i.response.send_message(embed=embed, view=PaymentConfirmation(engine, tx, cash),
                                  ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class PaymentForm(discord.ui.Modal):
    def __init__(self, engine, guild, owner, recipient):
        super().__init__(title="Chuyển token Market", timeout=180)
        self.engine, self.guild, self.owner = engine, guild, owner
        self.recipient = recipient.id
        self.value_input = discord.ui.TextInput(placeholder="Ví dụ 5000", max_length=19)
        self.add_item(discord.ui.Label(text="Số token muốn chuyển", component=self.value_input,
                                       description=f"Người nhận: {recipient.display_name}"[:100]))

    async def on_submit(self, i):
        if not await authorized(i, self.guild, self.owner):
            return
        raw = self.value_input.value.strip()
        if not raw.isascii() or not raw.isdecimal():
            await i.response.send_message("Hãy nhập số nguyên dương, ví dụ 5000.", ephemeral=True)
            return
        await review_payment(i, self.engine, self.recipient, int(raw))


class PaymentConfirmation(Panel):
    def __init__(self, engine, tx, cash):
        super().__init__(engine, tx.guild, tx.sender, timeout=120)
        self.tx, self.cash = tx, cash

    @discord.ui.button(label="Xác nhận", style=discord.ButtonStyle.success)
    async def confirm(self, i, button):
        if self.is_finished():
            return
        self.stop()
        await i.response.defer()
        tx = self.tx
        try:
            await i.guild.fetch_member(tx.recipient)
            if not allowed(i, "market"):
                raise TradeError("Bạn không còn quyền dùng /market.")
            remaining = self.engine.transfer(tx, expected=self.cash)
            message = (f"Đã chuyển **{points(tx.amount)} token** cho <@{tx.recipient}>. "
                       f"Bạn còn **{points(remaining)} token**.")
        except discord.NotFound:
            message = "Người nhận đã rời server. Chưa chuyển token."
        except discord.HTTPException:
            message = "Chưa kiểm tra được thành viên. Chưa chuyển token, hãy thử lại sau."
        except sqlite3.Error:
            log.exception("Lỗi lưu giao dịch chuyển token %s", tx.request)
            message = "Lỗi lưu dữ liệu. Hãy kiểm tra mục Giao dịch trong /market menu trước khi thử lại."
        except TradeError as exc:
            message = str(exc)
        await i.edit_original_response(content=message, embed=None, view=None,
                                       allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="Hủy")
    async def cancel(self, i, button):
        if self.is_finished():
            return
        self.stop()
        await i.response.edit_message(content="Đã hủy chuyển token.", embed=None, view=None)


class MarketCog(commands.Cog):
    def __init__(self, store):
        self.engine = Market(store.db)

    market = app_commands.Group(name="market", description="Game mô phỏng thị trường cổ phiếu", guild_only=True)

    @market.command(name="menu", description="Mở bảng giá và quản lý danh mục cổ phiếu")
    async def menu(self, interaction: discord.Interaction):
        view = Dashboard(self.engine, interaction.guild_id, interaction.user.id)
        embed, files = await view.presentation(interaction)
        await interaction.response.send_message(embed=embed, files=files, view=view, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @market.command(name="profile", description="Xem hồ sơ, tài sản, thứ hạng và số cổ phiếu của bạn ở từng công ty")
    async def profile(self, interaction: discord.Interaction):
        try:
            embed = profile_embed(self.engine, interaction.guild_id, interaction.user, quarter())
        except TradeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(embed=embed, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @market.command(name="pay", description="Chuyển token cho người chơi cùng server")
    @app_commands.describe(nguoi_nhan="Thành viên nhận token", so_tien="Số token muốn chuyển, bỏ trống để mở ô nhập")
    async def pay(self, interaction: discord.Interaction, nguoi_nhan: discord.Member,
                  so_tien: app_commands.Range[int, 1] | None = None):
        if nguoi_nhan.bot or nguoi_nhan.guild.id != interaction.guild_id or nguoi_nhan.id == interaction.user.id:
            await interaction.response.send_message("Hãy chọn một thành viên khác trong server, không chọn bot.",
                                                    ephemeral=True)
            return
        if so_tien is None:
            await interaction.response.send_modal(
                PaymentForm(self.engine, interaction.guild_id, interaction.user.id, nguoi_nhan))
        else:
            await review_payment(interaction, self.engine, nguoi_nhan.id, so_tien)

    @market.command(name="top", description="Xem top 10 tài sản trong server và thứ hạng của bạn")
    async def top(self, interaction: discord.Interaction):
        q = quarter()
        embed = discord.Embed(title=f"Wingsbeat  /  Xếp hạng  ·  {label(q)}", colour=0x5865F2,
                              description="Tổng tài sản = token trong ví + giá trị cổ phiếu hiện tại.")
        add_ranking(embed, self.engine, interaction.guild_id, interaction.user.id, q)
        await interaction.response.send_message(embed=embed, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @market.command(name="help", description="Xem toàn bộ lệnh và cách chơi Wingsbeat Market")
    async def market_help(self, interaction: discord.Interaction):
        view = MarketHelp(self.engine, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=help_embed(self.market), view=view, ephemeral=True)
