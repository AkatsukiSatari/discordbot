import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from music.player import Player, now_playing, safe
from music.search import MusicError, Search, Track, normalize

log = logging.getLogger(__name__)


class PickSong(discord.ui.View):
    def __init__(self, tracks: list[Track], owner: int):
        super().__init__(timeout=25)
        self.owner = owner
        self.selected = None
        menu = discord.ui.Select(
            placeholder="Chọn một bài trong 25 giây",
            options=[discord.SelectOption(label=t.title[:100], description=t.artist[:100],
                                          value=str(i)) for i, t in enumerate(tracks)],
        )

        async def select(interaction: discord.Interaction):
            if interaction.user.id != self.owner:
                await interaction.response.send_message("Chỉ người gọi lệnh được chọn bài.", ephemeral=True)
                return
            await interaction.response.defer()
            self.selected = tracks[int(menu.values[0])]
            self.stop()

        menu.callback = select
        self.add_item(menu)


class Session:
    def __init__(self):
        self.text_channel = None
        self.room = None
        self.player = Player(self.notify)
        self.requests = asyncio.Lock()
        self.connection = asyncio.Lock()
        self.pending = set()
        self.picker = None

    def notify(self, message: str):
        async def send(channel):
            try:
                await channel.send(message)
            except discord.HTTPException:
                log.warning("Không gửi được thông báo phát nhạc.")
        if self.text_channel:
            asyncio.create_task(send(self.text_channel))

    def check(self, interaction: discord.Interaction):
        state = getattr(interaction.user, "voice", None)
        channel = state.channel if state else None
        if not isinstance(channel, discord.VoiceChannel):
            raise MusicError("Hãy vào một phòng thoại thường trước khi điều khiển nhạc.")
        voice = interaction.guild.voice_client
        room = voice.channel if voice else self.room
        if room and room.id != channel.id:
            raise MusicError("Bạn cần ở cùng phòng thoại với bot.")
        return channel

    def clear(self):
        # Invalidate queued requests, including a late response after /stop.
        self.pending.clear()
        if self.picker:
            self.picker.stop()
        self.player.reset()
        self.room = None
        self.text_channel = None

    async def disconnect(self, guild):
        self.clear()
        async with self.connection:
            if guild.voice_client:
                await guild.voice_client.disconnect(force=True)

    async def request(self, interaction, query, enqueue, search):
        channel = self.check(interaction)
        if len(self.pending) >= 10:
            raise MusicError("Đang xử lý nhiều yêu cầu. Hãy thử lại sau.")
        self.room = channel
        ticket = object()
        self.pending.add(ticket)

        def ensure_active():
            if ticket not in self.pending:
                raise MusicError("Đã hủy yêu cầu phát nhạc.")

        try:
            # Serialize searches and choices to preserve the incoming command order.
            async with self.requests:
                ensure_active()
                hits = await search.find(query)
                ensure_active()
                track = hits[0]
                if len(hits) > 1 and normalize(track.title) != normalize(query):
                    picker = self.picker = PickSong(hits, interaction.user.id)
                    try:
                        await interaction.edit_original_response(content="Bạn muốn nghe bài nào?", view=picker)
                        await picker.wait()
                        ensure_active()
                        if picker.selected is None:
                            raise MusicError("Hết thời gian chọn bài.")
                        track = picker.selected
                    finally:
                        self.picker = None
                        picker.stop()

                async with self.connection:
                    ensure_active()
                    room = self.check(interaction)
                    perms = room.permissions_for(interaction.guild.me)
                    if not (perms.view_channel and perms.connect and perms.speak):
                        raise MusicError("Bot cần quyền View Channel, Connect và Speak trong phòng này.")
                    voice = interaction.guild.voice_client
                    if not voice:
                        voice = await room.connect(timeout=15, self_deaf=True)
                        self.player.idle_since = time.monotonic()
                    ensure_active()
                    self.check(interaction)
                    self.player.voice = voice
                    self.text_channel = interaction.channel
                    position = self.player.submit(track, enqueue)
                if position:
                    return f"Đã thêm **{safe(track.title)}** vào vị trí **{position}** trong hàng chờ."
                return now_playing(track)
        finally:
            self.pending.discard(ticket)
            if not self.pending and not interaction.guild.voice_client:
                self.room = None


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot, search: Search):
        self.bot = bot
        self.search = search
        self.sessions: dict[int, Session] = {}

    async def cog_load(self):
        self.check_idle.start()

    async def cog_unload(self):
        self.check_idle.cancel()
        for session in self.sessions.values():
            session.clear()

    def session(self, interaction):
        guild_id = interaction.guild_id
        if guild_id not in self.sessions:
            self.sessions[guild_id] = Session()
        return self.sessions[guild_id]

    async def request(self, interaction, query, enqueue):
        await interaction.response.defer(thinking=True)
        try:
            message = await self.session(interaction).request(interaction, query, enqueue, self.search)
        except MusicError as exc:
            message = str(exc)
        except TimeoutError:
            message = "Kết nối quá thời gian. Hãy thử lại."
        except Exception:
            log.exception("Không thể phát nhạc.")
            message = "Không thể phát nhạc. Kiểm tra kết nối phòng thoại và FFmpeg."
        await interaction.edit_original_response(content=message, view=None)

    @app_commands.command(name="play", description="Tìm bài trên Internet và phát ngay trong phòng thoại")
    @app_commands.guild_only()
    @app_commands.describe(ten_bai_hat="Tên bài hát, ví dụ Attic Secrets")
    async def play(self, interaction: discord.Interaction, ten_bai_hat: app_commands.Range[str, 1, 120]):
        await self.request(interaction, ten_bai_hat, False)

    @app_commands.command(name="queue", description="Thêm bài vào cuối hàng chờ hoặc xem danh sách")
    @app_commands.guild_only()
    @app_commands.describe(ten_bai_hat="Bỏ trống để xem hàng chờ")
    async def queue(self, interaction: discord.Interaction,
                    ten_bai_hat: app_commands.Range[str, 1, 120] | None = None):
        if ten_bai_hat is None:
            await interaction.response.send_message(self.session(interaction).player.summary())
        else:
            await self.request(interaction, ten_bai_hat, True)

    @play.autocomplete("ten_bai_hat")
    @queue.autocomplete("ten_bai_hat")
    async def suggest(self, interaction: discord.Interaction, current: str):
        songs = await self.search.suggest(current)
        return [app_commands.Choice(name=f"{t.title} · {t.artist}"[:100], value=t.title)
                for t in songs]

    @app_commands.command(name="loop", description="Bật hoặc tắt lặp lại bài đang nghe")
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction):
        session = self.session(interaction)
        try:
            session.check(interaction)
            enabled = session.player.toggle()
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message("🔂 Đã bật lặp bài hiện tại." if enabled else "Đã tắt lặp.")

    @app_commands.command(name="stop", description="Dừng nhạc, xóa hàng chờ và rời phòng thoại")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        session = self.session(interaction)
        try:
            session.check(interaction)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        await session.disconnect(interaction.guild)
        await interaction.edit_original_response(content="Đã dừng nhạc, xóa hàng chờ và rời phòng.")

    @commands.Cog.listener()
    async def on_guild_remove(self, guild):
        session = self.sessions.pop(guild.id, None)
        if session:
            session.clear()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        session = self.sessions.get(member.guild.id)
        if session and member.id == self.bot.user.id and before.channel and not after.channel:
            if session.player.voice and not member.guild.me.voice:
                session.clear()

    @tasks.loop(seconds=5)
    async def check_idle(self):
        for guild_id, session in list(self.sessions.items()):
            guild = self.bot.get_guild(guild_id)
            if not guild or session.pending or session.connection.locked():
                continue
            voice = guild.voice_client
            if not voice:
                if session.player.voice:
                    session.clear()
                continue
            try:
                empty = not any(not member.bot for member in voice.channel.members)
                if session.player.expired(empty, time.monotonic()):
                    await session.disconnect(guild)
            except Exception:
                log.exception("Lỗi kiểm tra phòng thoại %s", guild_id)

    @check_idle.before_loop
    async def before_idle(self):
        await self.bot.wait_until_ready()
