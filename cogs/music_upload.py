"""Link a user-provided recording to a search result, without fetching its audio."""
import discord
from discord import ui

from cogs.access import allowed


class UploadedSong(ui.View):
    def __init__(self, cog, owner, song):
        super().__init__(timeout=300)
        self.cog, self.owner, self.song = cog, owner, song

    async def submit(self, i, enqueue):
        command = "queue" if enqueue else "play"
        if i.user.id != self.owner or not allowed(i, command):
            await i.response.send_message(f"Bạn chưa có quyền dùng /{command} ở đây.", ephemeral=True)
            return
        if not self.song.local_path.is_file():
            await i.response.send_message("Tệp không còn trong thư viện.", ephemeral=True)
            return
        await self.cog.request(i, self.song, enqueue)

    @ui.button(label="Phát ngay", style=discord.ButtonStyle.success, emoji="▶️")
    async def play(self, i, button):
        await self.submit(i, False)

    @ui.button(label="Thêm vào hàng chờ", emoji="➕")
    async def queue(self, i, button):
        await self.submit(i, True)


class RecordingForm(ui.Modal):
    def __init__(self, cog, owner, ref):
        super().__init__(title="Thêm bản thu vào server", timeout=300)
        self.cog, self.owner, self.ref = cog, owner, ref
        self.audio = ui.FileUpload(min_values=1, max_values=1)
        self.name = ui.TextInput(default=ref.title[:100], max_length=100)
        self.artist = ui.TextInput(default=ref.author[:100], required=False, max_length=100)
        self.add_item(ui.Label(text="Tệp bạn có quyền phát trong server",
                               description="MP3, WAV, FLAC, OGG hoặc Opus · tối đa 64 MiB, 65 phút",
                               component=self.audio))
        self.add_item(ui.Label(text="Tên bài dùng khi tìm lại", component=self.name))
        self.add_item(ui.Label(text="Nghệ sĩ", component=self.artist))

    async def on_submit(self, i):
        if i.user.id != self.owner or not allowed(i, "upload"):
            await i.response.send_message("Bạn chưa có quyền dùng /upload.", ephemeral=True)
            return
        await self.cog.save_song(i, self.audio.values[0], self.name.value, self.artist.value,
                                 self.ref.album[:100], None, self.ref.link)


class RecordingMenu(ui.View):
    def __init__(self, cog, owner, refs):
        super().__init__(timeout=300)
        self.cog, self.owner, self.refs = cog, owner, refs
        self.choose.options = [
            discord.SelectOption(label=f"{n+1}. {ref.title}"[:100], value=str(n),
                                 description=" · ".join(filter(None, (ref.duration, ref.author)))[:100] or None)
            for n, ref in enumerate(refs)
        ]

    @ui.select(placeholder="Chọn kết quả để đính kèm bản thu của bạn")
    async def choose(self, i, menu):
        if i.user.id != self.owner or not allowed(i, "upload"):
            await i.response.send_message("Chỉ người gọi lệnh có quyền /upload mới dùng được menu này.",
                                          ephemeral=True)
            return
        ref = self.refs[int(menu.values[0])]
        await i.response.send_modal(RecordingForm(self.cog, self.owner, ref))
