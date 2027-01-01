import discord
from discord import app_commands
from discord.ext import commands

COMMANDS = ("poll", "endpoll", "market", "play", "queue", "loop", "stop", "upload",
            "bloxfruit", "storage", "random", "trade", "ah", "show", "upgrade")


def allowed(interaction, command):
    if command == "upgarde":
        command = "upgrade"
    if not interaction.guild_id:
        return False
    if command == "quyen":
        return interaction.permissions.administrator
    targets = interaction.client.store.rule(interaction.guild_id, command)
    if targets is None:
        if command == "upload":
            return interaction.permissions.manage_guild
        return command != "endpoll" or interaction.permissions.manage_messages
    if f"user:{interaction.user.id}" in targets:
        return True
    return any(f"role:{role.id}" in targets for role in interaction.user.roles)


class AccessTree(app_commands.CommandTree):
    async def interaction_check(self, interaction):
        name = interaction.data.get("name", "")
        if allowed(interaction, name):
            return True
        if interaction.type == discord.InteractionType.autocomplete:
            await interaction.response.autocomplete([])
        else:
            await interaction.response.send_message(
                f"Bạn chưa được cấp quyền dùng /{name}. Hãy liên hệ quản trị viên server.",
                ephemeral=True,
            )
        return False


def describe_rule(command, targets):
    if targets is None:
        policy = {"endpoll": "người có quyền Quản lý tin nhắn",
                  "upload": "người có quyền Quản lý máy chủ"}.get(command, "theo quyền Discord")
    elif not targets:
        policy = "đã khóa cho tất cả. Dùng Thêm hoặc Đặt lại để mở."
    else:
        mentions = []
        for target in sorted(targets):
            kind, uid = target.split(":")
            mentions.append(f"<@&{uid}>" if kind == "role" else f"<@{uid}>")
        policy = ", ".join(mentions)
    return f"**/{command}** — {policy}"


def target_keys(values, gid):
    keys = set()
    for value in values:
        if not isinstance(value, (discord.Member, discord.Role)) or value.guild.id != gid:
            raise ValueError("Chỉ chọn thành viên hoặc vai trò trong server này.")
        role = isinstance(value, discord.Role)
        if role and value.is_default():
            raise ValueError("Hãy dùng Đặt lại thay cho @everyone.")
        keys.add(f"{'role' if role else 'user'}:{value.id}")
    return keys


class AccessMenu(discord.ui.View):
    def __init__(self, origin, command="poll", selected=None, page=0, reset=False, note=""):
        super().__init__(timeout=300)
        self.origin = origin
        self.owner = origin.user.id
        self.gid = origin.guild_id
        self.store = origin.client.store
        self.command = command
        self.selected = selected or set()
        self.snapshot = self.store.rule(self.gid, command)
        self.reset = reset
        self.note = note
        count = len(self.snapshot or ())
        self.pages = max(1, (count + 24) // 25)
        self.page = min(max(0, page), self.pages - 1)
        self.prev.disabled = not self.page
        self.next_page.disabled = self.page + 1 >= self.pages
        self.add.disabled = not (self.selected - (self.snapshot or set())) or reset
        self.remove.disabled = not (self.selected & (self.snapshot or set())) or reset
        self.restore.disabled = self.snapshot is None
        if reset:
            self.restore.label = "Xác nhận đặt lại"
            self.restore.style = discord.ButtonStyle.danger
        self.choose.options = [
            discord.SelectOption(label="/" + name, value=name, default=name == command)
            for name in COMMANDS
        ]
        self.people.default_values = [
            discord.SelectDefaultValue(id=int(key.split(":")[1]),
                type=discord.SelectDefaultValueType.role if key.startswith("role:")
                else discord.SelectDefaultValueType.user) for key in sorted(self.selected)
        ]

    def embed(self):
        current = self.snapshot
        if current:
            current = sorted(current)[25 * self.page:25 * (self.page + 1)]
        embed = discord.Embed(title=f"Phân quyền • /{self.command}", colour=0x5865F2,
                              description="Chọn lệnh và tối đa **25 thành viên hoặc vai trò**. Nhấn **Thêm** hoặc **Gỡ** để lưu.")
        count = len(self.snapshot or ())
        heading = "Quyền mặc định" if self.snapshot is None else f"Danh sách được phép · {count}"
        embed.add_field(name=heading,
                        value=describe_rule(self.command, current), inline=False)
        if self.selected:
            embed.add_field(name=f"Đang chọn · {len(self.selected)}",
                            value=describe_rule(self.command, self.selected), inline=False)
        if self.reset:
            message = "Nhấn **Xác nhận đặt lại** để xóa giới hạn tùy chỉnh. Chọn lại lệnh để hủy."
        elif self.note:
            message = self.note
        elif self.snapshot is None:
            message = "Thêm lần đầu sẽ giới hạn lệnh cho các đối tượng đã chọn."
        elif self.snapshot and self.snapshot <= self.selected:
            message = "Gỡ các mục này sẽ khóa lệnh cho tất cả mọi người."
        else:
            message = "Gỡ hết sẽ khóa lệnh. Đặt lại để dùng quyền mặc định."
        embed.add_field(name="Thao tác", value=message, inline=False)
        embed.set_footer(text=f"Trang {self.page+1}/{self.pages} • Menu riêng • Hết hạn sau 5 phút không thao tác")
        return embed

    async def interaction_check(self, i):
        if self.is_finished():
            await i.response.send_message("Menu đã hết hạn. Gõ /quyen để mở lại.", ephemeral=True)
            return False
        if i.guild_id == self.gid and i.user.id == self.owner and i.permissions.administrator:
            return True
        await i.response.send_message("Bạn không có quyền dùng menu này.", ephemeral=True)
        return False

    async def show(self, i, **changes):
        args = dict(command=self.command, page=self.page, selected=self.selected)
        args.update(changes)
        view = AccessMenu(self.origin, **args)
        self.stop()
        await i.response.edit_message(embed=view.embed(), view=view,
                                      allowed_mentions=discord.AllowedMentions.none())

    async def on_timeout(self):
        try:
            await self.origin.edit_original_response(content="Menu đã hết hạn. Gõ /quyen để mở lại.", embed=None, view=None)
        except discord.HTTPException:
            pass

    @discord.ui.select(placeholder="Chọn lệnh cần quản lý", row=0)
    async def choose(self, i, menu):
        await self.show(i, command=menu.values[0], selected=set(), page=0)

    @discord.ui.select(cls=discord.ui.MentionableSelect, placeholder="Đối tượng • Chọn tối đa 25 thành viên hoặc vai trò",
                       min_values=0, max_values=25, row=1)
    async def people(self, i, menu):
        try:
            selected = target_keys(menu.values, self.gid)
        except ValueError as exc:
            await self.show(i, selected=set(), note=str(exc))
            return
        await self.show(i, selected=selected)

    async def apply(self, i, operation):
        current = self.store.rule(self.gid, self.command)
        if current != self.snapshot:
            await self.show(i, selected=set(), note="Quyền vừa thay đổi. Hãy xem lại danh sách rồi chọn lại.")
            return
        if operation != "reset" and not self.selected:
            await self.show(i, note="Hãy chọn thành viên hoặc vai trò trước.")
            return
        if operation == "reset":
            updated = None
            note = "Đã khôi phục quyền mặc định."
        elif operation == "add":
            updated = (current or set()) | self.selected
            note = f"Đã thêm {len(updated) - len(current or ())} đối tượng."
        elif operation == "remove" and current:
            updated = (current or set()) - self.selected
            note = f"Đã gỡ {len(current or ()) - len(updated)} đối tượng."
        else:
            await self.show(i, note="Không có mục nào để gỡ.")
            return
        self.store.set_rule(self.gid, self.command, updated)
        await self.show(i, selected=set(), note=note)

    @discord.ui.button(label="Thêm", style=discord.ButtonStyle.success, row=2)
    async def add(self, i, button):
        await self.apply(i, "add")

    @discord.ui.button(label="Gỡ", style=discord.ButtonStyle.danger, row=2)
    async def remove(self, i, button):
        await self.apply(i, "remove")

    @discord.ui.button(label="Đặt lại", row=2)
    async def restore(self, i, button):
        if self.reset:
            await self.apply(i, "reset")
        else:
            await self.show(i, reset=True, selected=set())

    @discord.ui.button(label="‹ Trước", row=3)
    async def prev(self, i, button):
        await self.show(i, page=self.page-1)

    @discord.ui.button(label="Sau ›", row=3)
    async def next_page(self, i, button):
        await self.show(i, page=self.page+1)

    @discord.ui.button(label="Đóng", row=3)
    async def close_menu(self, i, button):
        await i.response.edit_message(content="Đã đóng menu phân quyền.", view=None, embed=None)
        self.stop()


class Access(commands.Cog):
    @app_commands.command(name="quyen", description="Mở menu quản lý quyền sử dụng lệnh Wingsbeat")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def quyen(self, interaction: discord.Interaction):
        menu = AccessMenu(interaction)
        await interaction.response.send_message(embed=menu.embed(), view=menu, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())
