"""Discord views for the illustrated catalog and per-guild exchange."""
import asyncio
import logging
import secrets
from io import BytesIO
from math import ceil

import discord
from discord import app_commands, ui
from discord.ext import commands

import fruit_art as art
from cogs.access import allowed
from fruit import CATALOG, NEXT_TIER, TIERS, UPGRADE_COUNT, Collection, describe, money, parse_items
from market import TradeError

log = logging.getLogger(__name__)
GOLD = 0xFFCB68
PAGE = 7
NAMES = {"bloxfruit": "Bộ sưu tập", "storage": "Kho fruit", "trade": "Trao đổi",
         "ah": "Chợ fruit", "show": "Top 5", "random": "Xem ảnh", "upgrade": "Nâng cấp"}


def card(title, body="", color=GOLD):
    return discord.Embed(title=title, description=body, colour=color)


async def error(i, msg):
    if i.response.is_done():
        await i.followup.send(msg, ephemeral=True)
    else:
        await i.response.send_message(msg, ephemeral=True)


async def present(i, embed, view=None, picture=None, *, fresh=False, public=False):
    if not i.response.is_done():
        await i.response.defer(thinking=fresh, ephemeral=not public)
    files = []
    if picture and i.app_permissions.attach_files:
        func, args, filename = picture
        try:
            data = await asyncio.to_thread(func, *args)
            files.append(discord.File(BytesIO(data), filename=filename))
            embed.set_image(url="attachment://" + filename)
        except OSError:
            log.warning("Không thể vẽ ảnh fruit.", exc_info=True)
    await i.edit_original_response(content=None, embed=embed, view=view, attachments=files,
                                   allowed_mentions=discord.AllowedMentions.none())


def access(i, gid, uid, cmd):
    return i.guild_id == gid and i.user.id == uid and allowed(i, cmd)


def page_slice(values, page):
    pages = max(1, ceil(len(values)/PAGE))
    page = max(0, min(pages-1, page))
    return values[page*PAGE:(page+1)*PAGE], page, pages


def summary(offer):
    if offer.want:
        return f"{describe(offer.give)} ⇄ {describe(offer.want)}"
    return f"{describe(offer.give)} · {money(offer.price)}"


class Menu(ui.View):
    def __init__(self, cog, i, cmd):
        super().__init__(timeout=300)
        self.cog, self.db = cog, cog.db
        self.gid, self.owner, self.cmd = i.guild_id, i.user.id, cmd
        self.busy = False

    async def interaction_check(self, i):
        if self.is_finished() or self.busy or not access(i, self.gid, self.owner, self.cmd):
            await error(i, "Bảng đang xử lý, đã hết hạn hoặc bạn không có quyền. Hãy mở lại lệnh.")
            return False
        return True

    async def on_error(self, i, exc, item):
        if isinstance(exc, TradeError):
            await error(i, str(exc))
            return
        log.error("Lỗi menu fruit", exc_info=exc)
        await error(i, "Không cập nhật được bảng. Kiểm tra lại kho trước khi thao tác tiếp.")

    def button(self, text, handler, row, *, disabled=False, style=discord.ButtonStyle.secondary):
        button = ui.Button(label=text, row=row, style=style, disabled=disabled)
        if handler is not None:
            button.callback = handler
        self.add_item(button)

    def select(self, hint, options, handler, row=0):
        menu = ui.Select(placeholder=hint, options=options, row=row)

        async def pick(i):
            await handler(i, menu.values[0])

        menu.callback = pick
        self.add_item(menu)

    def nav(self, row=4):
        for cmd in ("bloxfruit", "storage", "trade", "ah", "show"):
            async def go(i, dest=cmd):
                await self.cog.open(i, dest)

            self.button(NAMES[cmd], go, row, disabled=self.cmd == cmd,
                        style=discord.ButtonStyle.primary if self.cmd == cmd else discord.ButtonStyle.secondary)

    def pages(self, page, pages, change):
        if pages > 1:
            self.button("‹ Trước", lambda i: change(i, page-1), 2, disabled=page == 0)
            self.button(f"{page+1} / {pages}", None, 2, disabled=True)
            self.button("Sau ›", lambda i: change(i, page+1), 2, disabled=page+1 == pages)

    async def confirm(self, i, title, text, operation, label, back):
        view = Menu(self.cog, i, self.cmd)
        request = i.id

        async def execute(click):
            if view.busy:
                return
            view.busy = True
            try:
                notice = operation(request)
            except TradeError as exc:
                notice = str(exc)
            finally:
                view.stop()
            await self.cog.open(click, self.cmd, notice=notice)

        view.button(label, execute, 0, style=discord.ButtonStyle.success)
        view.button("Hủy", back, 0)
        await present(i, card(title, text), view)
        self.stop()

    async def catalog(self, i, tier="Common", page=0):
        view = Menu(self.cog, i, "bloxfruit")
        all_names = [k for k, f in CATALOG.items() if f.tier == tier]
        names, page, pages = page_slice(all_names, page)
        view.select("Chọn tier", [
            discord.SelectOption(label=t, value=t, default=t == tier) for t in TIERS
        ], view.catalog)
        view.pages(page, pages, lambda click, p: view.catalog(click, tier, p))
        view.button("Về Common Chest", lambda click: self.cog.open(click, "bloxfruit"), 3)
        view.nav()
        title = f"{tier} · {len(all_names)} loại"
        embed = card(title, "\n".join(f"**{n}** · {money(CATALOG[n].price)}" for n in names),
                     int(TIERS[tier][1:], 16))
        embed.set_footer(text="Giá trị tham khảo cho trao đổi • Danh mục chỉ để xem")
        await present(i, embed, view, (art.table, (title, names), "catalog.png"))
        self.stop()

    async def choose_upgrade(self, i, tier):
        free = self.db.materials(self.gid, self.owner)[tier]
        if sum(free.values()) < UPGRADE_COUNT:
            raise TradeError("Kho vừa thay đổi. Hãy cập nhật lại bảng nâng cấp.")
        higher = NEXT_TIER[tier]
        view = Menu(self.cog, i, "upgrade")
        targets = [f for f in CATALOG.values() if f.tier == higher]

        async def choose(click, name):
            await click.response.send_modal(UpgradeForm(view, free, name))

        view.select(f"Chọn 1 fruit {higher} muốn nhận", [
            discord.SelectOption(label=f.name, value=f.name, description=money(f.price))
            for f in targets], choose)
        view.button("Chọn lại tier", lambda x: self.cog.open(x, "upgrade"), 1)
        view.nav()
        embed = card(f"{tier} → {higher}", f"**Có thể dùng**\n{describe(free)}\n\n"
                     "Chọn trái muốn nhận rồi kiểm tra hoặc sửa danh sách 8 trái dùng để ghép.",
                     int(TIERS[higher][1:], 16))
        await present(i, embed, view)
        self.stop()

    async def offer_detail(self, i, offer):
        mine = offer.owner == self.owner
        if offer.want:
            text = (f"Chủ tin đưa **{describe(offer.give)}** · {money(self.db.value(offer.give))}\n"
                    f"Chủ tin nhận **{describe(offer.want)}** · {money(self.db.value(offer.want))}")
        else:
            text = f"**{describe(offer.give)}** · Giá cả lô **{money(offer.price)}**"
        text += f"\nChủ tin <@{offer.owner}> · Hết hạn <t:{offer.expires}:R>"

        def settle(request):
            self.db.settle(self.gid, self.owner, offer, request, cancel=mine)
            return "Đã gỡ tin và mở khóa fruit." if mine else f"Đã nhận **{describe(offer.give)}**."

        await self.confirm(i, NAMES[self.cmd], text, settle,
                           "Gỡ tin" if mine else ("Đồng ý đổi" if offer.want else "Mua cả lô"),
                           lambda x: self.cog.open(x, self.cmd))


class UpgradeForm(ui.Modal):
    def __init__(self, origin, free, target):
        super().__init__(title=f"Nâng cấp thành {target}", timeout=300)
        self.origin, self.target = origin, target
        remaining = UPGRADE_COUNT
        parts = []
        for name in sorted(free, key=lambda n: (CATALOG[n].price or 0, n)):
            used = min(remaining, free[name])
            parts.append(f"{name}*{used}")
            remaining -= used
            if not remaining:
                break
        self.ingredients = ui.TextInput(default=", ".join(parts), max_length=350,
                                        style=discord.TextStyle.paragraph)
        self.add_item(ui.Label(text="8 fruit sẽ bị trừ",
                               description="Gợi ý ưu tiên trái giá thấp. Sửa theo mẫu Rocket*5, Spin*3.",
                               component=self.ingredients))

    async def on_submit(self, i):
        v = self.origin
        if not await v.interaction_check(i):
            return
        try:
            items = parse_items(self.ingredients.value, limit=UPGRADE_COUNT)
            v.db.check_upgrade(v.gid, v.owner, items, self.target)
        except TradeError as exc:
            await error(i, str(exc))
            return

        def apply(request):
            v.db.upgrade(v.gid, v.owner, items, self.target, request)
            return f"Đã ghép thành công 1 {self.target} · {CATALOG[self.target].tier}."

        total = sum((CATALOG[n].price or 0) * qty for n, qty in items.items())
        fruit = CATALOG[self.target]
        await v.confirm(i, "Xác nhận nâng cấp",
                        f"**Trừ khỏi kho** · {money(total)}\n{describe(items)}\n\n"
                        f"**Nhận** · 1 {fruit.name} · {fruit.tier} · {money(fruit.price)}\n"
                        "Giá trị chỉ để tham khảo. Ví $ giữ nguyên. Không thể hoàn tác.",
                        apply, "Ghép 8 → 1", lambda x: v.cog.open(x, "upgrade"))


class PostForm(ui.Modal):
    def __init__(self, origin):
        trade = origin.cmd == "trade"
        super().__init__(title="Tạo đề nghị trao đổi" if trade else "Đăng bán fruit", timeout=300)
        self.origin = origin
        self.give = ui.TextInput(max_length=180, placeholder="Rocket*2, Spin" if trade else "Rocket*2")
        self.want = ui.TextInput(max_length=180 if trade else 19,
                                placeholder="Blade*3" if trade else "50000")
        self.add_item(ui.Label(text="Fruit bạn đưa" if trade else "Fruit và số lượng",
                               description="Thêm *số lượng sau tên. Bỏ trống số lượng để chọn 1.",
                               component=self.give))
        self.add_item(ui.Label(text="Fruit bạn muốn nhận" if trade else "Giá bán cả lô ($)",
                               component=self.want))

    async def on_submit(self, i):
        v = self.origin
        if v.is_finished() or not access(i, v.gid, v.owner, v.cmd):
            await error(i, "Hãy mở lại bảng của bạn.")
            return
        try:
            give = parse_items(self.give.value)
            price = want = None
            if v.cmd == "trade":
                want = parse_items(self.want.value)
                v.db.validate_trade(give, want)
                text = (f"Đưa **{describe(give)}** · {money(v.db.value(give))}\n"
                        f"Nhận **{describe(want)}** · {money(v.db.value(want))}")
            else:
                raw = self.want.value.strip()
                if not raw.isascii() or not raw.isdecimal() or not 0 < int(raw) < 2**63 or len(give) != 1:
                    raise TradeError("Nhập một loại fruit và giá bán nguyên dương cho cả lô.")
                price = int(raw)
                v.db.value(give)
                text = f"Bán **{describe(give)}** với giá cả lô **{money(price)}**."
            v.db.check_post(v.gid, v.owner, give)
        except TradeError as exc:
            await error(i, str(exc))
            return

        def post(request):
            v.db.post(v.gid, v.owner, give, request, price=price, want=want)
            return "Đã đăng tin trong server. Fruit được giữ cho tin này tối đa 24 giờ."

        await v.confirm(i, "Kiểm tra trước khi đăng", text + "\nMọi người trong server đều có thể nhận tin.",
                        post, "Đăng trong 24 giờ", lambda x: v.cog.open(x, v.cmd))


class FruitCog(commands.Cog):
    def __init__(self, store):
        self.db = Collection(store.db)

    async def open(self, i, cmd, *, page=0, fresh=False, notice="", mine=False):
        if not allowed(i, cmd):
            await error(i, f"Bạn chưa có quyền dùng /{cmd}.")
            return
        gid, uid = i.guild_id, i.user.id
        view = Menu(self, i, cmd)
        picture = None
        try:
            cash = self.db.cash(gid, uid)
            wallet = "Ví Market  **" + money(cash) + "**"
        except TradeError:
            wallet = "Mở `/market menu` để tạo ví."
        if cmd == "bloxfruit":
            embed = card("Common Chest · Danh mục", wallet + "\n"
                         f"**{len(CATALOG)} fruit** · **{len(TIERS)} tier**\n"
                         "Chỉ xem hình và giá trị. Xem ảnh không trừ $ hoặc thêm fruit vào kho.")
            picture = (art.banner, (), "common-chest.png")
            view.select("Chọn loại chest", [discord.SelectOption(label="Common Chest", value="Common")],
                        view.catalog)
            view.button("Danh sách", view.catalog, 1, style=discord.ButtonStyle.primary)
            view.button("Xem ảnh ngẫu nhiên", lambda x: self.open(x, "random"), 1)
            view.button("Tỷ lệ bộ sưu tập", self.distribution, 1)
        elif cmd == "random":
            name = secrets.choice(tuple(CATALOG))
            f = CATALOG[name]
            embed = card(f"{name} · {f.tier}", f"{money(f.price)} · Ảnh minh họa miễn phí. Ví và kho giữ nguyên.",
                         int(TIERS[f.tier][1:], 16))
            picture = (art.showcase, (name,), "illustration.gif")
            view.button("Xem ảnh khác", lambda x: self.open(x, "random"), 1)
        elif cmd == "upgrade":
            groups = self.db.materials(gid, uid)
            options = []
            embed = card("Nâng cấp fruit · 8 → 1",
                         "Dùng 8 trái cùng tier, có thể khác loại. Chọn đúng 1 trái tier kế tiếp. "
                         "Trái đang rao bán hoặc chờ đổi được giữ nguyên.")
            for tier, items in groups.items():
                count = sum(items.values())
                route = f"{tier} → {NEXT_TIER[tier]}"
                status = f"{count} trái khả dụng"
                if count >= UPGRADE_COUNT:
                    options.append(discord.SelectOption(label=route, value=tier, description=status))
                    status += f" · đủ ghép {count // UPGRADE_COUNT} lần"
                else:
                    status += f" · thiếu {UPGRADE_COUNT-count}"
                embed.add_field(name=route, value=status, inline=False)
            embed.set_footer(text="Mythical là tier cao nhất • Nâng cấp không tốn $")
            if options:
                view.select("Chọn tier nguyên liệu", options, view.choose_upgrade)
            view.button("Cập nhật", lambda x: self.open(x, "upgrade"), 1)
        elif cmd in ("storage", "show"):
            top = cmd == "show"
            if not top:
                view.button("Nâng cấp 8 → 1", lambda x: self.open(x, "upgrade"), 1,
                            style=discord.ButtonStyle.primary)
            stock = self.db.top(gid, uid) if top else self.db.inventory(gid, uid)
            names, page, pages = page_slice([n for n in (stock if top else CATALOG) if n in stock], page)
            title = "Top 5 fruit theo đơn giá" if top else f"Kho fruit · {len(stock)} loại"
            header = f"<@{uid}>" if top else wallet
            embed = card(title, header)
            if names:
                rows = []
                for name in names:
                    qty, sale, trade = stock[name]
                    f = CATALOG[name]
                    rows.append(f"**{name}** · {f.tier} · {money(f.price)} · ×{qty} "
                                f"· Rao bán {sale} · Đổi {trade}")
                if not i.app_permissions.attach_files:
                    embed.description += "\n" + "\n".join(rows)
                else:
                    picture = (art.table, (title, names, stock), "fruit.png")
                    embed.add_field(name="Đang sở hữu", value=" · ".join(
                        f"{n} ×{stock[n][0]}" for n in names), inline=False)
                embed.set_footer(text="Tổng gồm cả fruit đang rao bán và chờ đổi • Giá tính trên mỗi fruit")
            else:
                embed.description += "\nKho đang trống. Mở `/bloxfruit gacha` để xem bộ sưu tập."
            view.pages(page, pages, lambda x, p: self.open(x, cmd, page=p))
        else:
            trade = cmd == "trade"
            offers = self.db.offers(gid, cmd, owner=uid if mine else None)
            entries, page, pages = page_slice(offers, page)
            title = NAMES[cmd] + (" · Tin của bạn" if mine else " · Toàn server")
            rule = ("Tổng giá trị hai bên chênh tối đa 50% bên thấp hơn. Mỗi bên tối đa 5 loại."
                    if trade else "Mua theo giá cả lô. Chọn tin của bạn để gỡ và lấy lại fruit.")
            embed = card(title, wallet + "\n" + rule)
            if entries:
                for n, offer in enumerate(entries, 1):
                    author = "Bạn" if offer.owner == uid else f"<@{offer.owner}>"
                    embed.add_field(name=f"{n:02} · {summary(offer)}"[:255],
                                    value=f"{author} · Hết hạn <t:{offer.expires}:R>", inline=False)
                async def choose(click, value):
                    await view.offer_detail(click, entries[int(value)])
                view.select("Xem chi tiết hoặc gỡ tin của bạn", [
                    discord.SelectOption(label=f"{n+1:02} · {summary(o)}"[:100], value=str(n))
                    for n, o in enumerate(entries)], choose)
            else:
                embed.add_field(name="Chưa có tin", value="Tin mới sẽ hiện ở đây.")
            embed.set_footer(text="Tin có hiệu lực 24 giờ • Chỉ người đầu tiên xác nhận thành công nhận được lô")
            async def create(click):
                if not any(t > s+d for t, s, d in self.db.inventory(gid, uid).values()):
                    raise TradeError("Chưa có fruit khả dụng trong kho.")
                await click.response.send_modal(PostForm(view))
            view.button("Tạo đề nghị" if trade else "Đăng bán", create, 1, style=discord.ButtonStyle.success)
            view.button("Tất cả" if mine else "Tin của tôi", lambda x: self.open(x, cmd, mine=not mine), 1)
            view.button("Cập nhật", lambda x: self.open(x, cmd, page=page, mine=mine), 1)
            view.pages(page, pages, lambda x, p: self.open(x, cmd, page=p, mine=mine))
        if notice:
            embed.description = f"**{notice}**\n\n" + embed.description
        view.nav()
        public = fresh and cmd == "show"
        await present(i, embed, None if public else view, picture, fresh=fresh, public=public)

    async def distribution(self, i):
        embed = card("Tỷ lệ bộ sưu tập", "Tỷ trọng số mẫu trong thư viện theo từng tier.")
        for tier in TIERS:
            count = sum(f.tier == tier for f in CATALOG.values())
            embed.add_field(name=tier, value=f"{count}/{len(CATALOG)} · {count/len(CATALOG):.1%}")
        await present(i, embed, picture=(art.distribution, (), "tiers.png"), fresh=True)

    bloxfruit = app_commands.Group(name="bloxfruit", description="Bộ sưu tập fruit", guild_only=True)
    random_group = app_commands.Group(name="random", description="Xem ảnh fruit miễn phí", guild_only=True)
    storage = app_commands.Group(name="storage", description="Kho đồ cá nhân", guild_only=True)
    upgrade = app_commands.Group(name="upgrade", description="Nâng cấp fruit", guild_only=True)
    upgarde = app_commands.Group(name="upgarde", description="Tên khác của /upgrade", guild_only=True)
    ah = app_commands.Group(name="ah", description="Chợ trong server", guild_only=True)
    sell = app_commands.Group(name="sell", description="Đăng bán trong server", parent=ah)
    show = app_commands.Group(name="show", description="Khoe bộ sưu tập", guild_only=True)

    @bloxfruit.command(name="gacha", description="Xem danh mục Common Chest, ảnh, tier và giá trị fruit")
    async def home(self, i: discord.Interaction):
        await self.open(i, "bloxfruit", fresh=True)

    @random_group.command(name="common", description="Xem ảnh động trong bộ sưu tập miễn phí, không nhận vật phẩm")
    async def common(self, i: discord.Interaction):
        await self.open(i, "random", fresh=True)

    @storage.command(name="fruit", description="Xem kho cá nhân và số fruit đang rao bán, trao đổi")
    async def inventory(self, i: discord.Interaction):
        await self.open(i, "storage", fresh=True)

    @upgrade.command(name="fruit", description="Ghép 8 fruit cùng tier thành 1 fruit ở tier kế tiếp")
    async def upgrade_fruit(self, i: discord.Interaction):
        await self.open(i, "upgrade", fresh=True)

    @upgarde.command(name="fruit", description="Mở nâng cấp 8 fruit cùng tier như /upgrade fruit")
    async def upgrade_alias(self, i: discord.Interaction):
        await self.open(i, "upgrade", fresh=True)

    @app_commands.command(name="trade", description="Đổi fruit với thành viên trong server")
    @app_commands.guild_only()
    async def trade(self, i: discord.Interaction):
        await self.open(i, "trade", fresh=True)

    @sell.command(name="fruit", description="Mở chợ để mua, bán và quản lý tin rao fruit")
    async def bazaar(self, i: discord.Interaction):
        await self.open(i, "ah", fresh=True)

    @show.command(name="mytop", description="Chia sẻ 5 loại fruit có giá trị cao nhất của bạn trong kênh này")
    async def mytop(self, i: discord.Interaction):
        await self.open(i, "show", fresh=True)
