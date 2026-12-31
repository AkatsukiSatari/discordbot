import asyncio
import logging
import time
from dataclasses import replace

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.access import allowed
from cogs.music_panel import Controls, artwork, notice
from cogs.music_upload import RecordingMenu, UploadedSong
from music.player import Player, safe
from music.search import MusicError, NoRecording, Search, Track, media_link, normalize

log = logging.getLogger(__name__)
EMPTY_TIMEOUT = 5 * 60
PROVIDERS = [
    app_commands.Choice(name="Tự động", value="auto"),
    app_commands.Choice(name="Thư viện server", value="library"),
    app_commands.Choice(name="Trực tuyến • CC0", value="online"),
    app_commands.Choice(name="YouTube • Tra cứu", value="youtube"),
    app_commands.Choice(name="Spotify • Tra cứu", value="spotify"),
]


def track_details(track):
    parts = ["Server" if track.local_path else "CC0", track.duration, track.artist, track.album]
    return " · ".join(filter(None, parts))[:100]


class PickSong(discord.ui.View):
    def __init__(self, tracks: list[Track], owner: int):
        super().__init__(timeout=25)
        self.owner = owner
        self.selected = None
        menu = discord.ui.Select(
            placeholder="Chọn một bài trong 25 giây",
            options=[discord.SelectOption(label=t.title[:100], description=track_details(t),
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


def reference_card(ref, alternatives=()):
    source = "Spotify" if "open.spotify.com/" in ref.link else "YouTube"
    card = discord.Embed(title=safe(ref.title), url=ref.link, colour=0x5865F2)
    card.set_author(name=f"Tra cứu trên {source}")
    if ref.cover:
        card.set_thumbnail(url=ref.cover)
    if ref.author:
        card.add_field(name="Nghệ sĩ" if source == "Spotify" else "Kênh", value=safe(ref.author))
    if ref.album:
        card.add_field(name="Album", value=safe(ref.album))
    if ref.duration:
        card.add_field(name="Thời lượng", value=ref.duration)
    for other in alternatives:
        service = "Spotify" if "open.spotify.com/" in other.link else "YouTube"
        detail = " · ".join(filter(None, (safe(other.author), other.duration)))
        card.add_field(name=service, value=f"[{safe(other.title)}]({other.link})\n{detail}", inline=False)
    return card


class Session:
    def __init__(self):
        self.text_channel = None
        self.room = None
        self.empty_since = None
        self.playback_id = 0
        self.player = Player(self.notify, changed=self.changed)
        self.panel = self.controls = None
        self.show_cover = self.can_attach = True
        self.show_next = False
        self.avatar = None
        self.updates = asyncio.Lock()
        self.requests = asyncio.Lock()
        self.connection = asyncio.Lock()
        self.pending = set()
        self.picker = None

    def changed(self):
        if self.panel:
            asyncio.create_task(self.refresh())

    async def render_panel(self, edit, content=None):
        # A Components V2 message must remain V2 even when playback has stopped.
        if self.controls:
            self.controls.stop()
            self.controls = None
        while True:
            track = self.player.current
            image, files = None, []
            try:
                if track and self.show_cover:
                    if self.can_attach:
                        image, files = await asyncio.to_thread(artwork, track, True, self.avatar)
                    else:
                        image, files = artwork(track, False, self.avatar)
                if track is not self.player.current:
                    continue
                controls = Controls(self, image, content) if track else None
                view = controls or notice("Đã hết nhạc. Dùng /play để chọn bài mới.")
                message = await edit(view=view, attachments=files, content=None, embeds=[],
                                     allowed_mentions=discord.AllowedMentions.none())
            except discord.Forbidden:
                if not files:
                    raise
                self.can_attach = False
                continue
            finally:
                for f in files:
                    f.close()
            if track is self.player.current:
                self.controls = controls
                return message
            if controls:
                controls.stop()

    async def refresh(self):
        async with self.updates:
            if self.panel:
                try:
                    await self.render_panel(self.panel.edit)
                except discord.NotFound:
                    self.panel = None
                except discord.HTTPException:
                    log.warning("Không cập nhật được bảng nhạc.")

    async def show(self, interaction, content=None):
        async with self.updates:
            old = self.panel
            self.can_attach = interaction.app_permissions.attach_files
            self.avatar = interaction.client.user.display_avatar.url
            msg = await self.render_panel(interaction.edit_original_response, content)
            self.panel = interaction.channel.get_partial_message(msg.id)
            if old:
                try:
                    await old.edit(view=notice("Đã chuyển bảng điều khiển sang tin nhắn mới."), attachments=[])
                except discord.HTTPException:
                    pass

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

    def room_expired(self, room, now):
        if self.room is None or self.room.id != room.id:
            self.empty_since = None
        self.room = room
        members = room.members
        # Unknown voice states can belong to humans while Discord rebuilds its cache.
        if any(not m.bot for m in members) or len(members) < len(room.voice_states):
            self.empty_since = None
        elif self.empty_since is None:
            self.empty_since = now
        return self.empty_since is not None and now - self.empty_since >= EMPTY_TIMEOUT

    def clear(self, *, keep_voice=False):
        # Invalidate queued requests, including a late response after /stop.
        self.playback_id += 1
        self.pending.clear()
        if self.picker:
            self.picker.stop()
        self.player.reset(keep_voice=keep_voice)
        self.show_cover = True
        self.show_next = False
        if self.controls:
            self.controls.stop()
        self.controls = None
        panel, self.panel = self.panel, None
        if panel:
            async def close():
                try:
                    async with self.updates:
                        await panel.edit(view=notice("Đã dừng phát và xóa hàng chờ."), attachments=[])
                except discord.HTTPException:
                    pass
            asyncio.create_task(close())
        if not keep_voice:
            self.room = None
            self.empty_since = None
        self.text_channel = None

    async def disconnect(self, guild):
        self.clear()
        async with self.connection:
            if guild.voice_client:
                await guild.voice_client.disconnect(force=True)

    async def request(self, interaction, query, enqueue, search, provider="auto"):
        channel = self.check(interaction)
        if len(self.pending) >= 10:
            raise MusicError("Đang xử lý nhiều yêu cầu. Hãy thử lại sau.")
        self.room = channel
        self.empty_since = None
        ticket = object()
        self.pending.add(ticket)

        def ensure_active():
            if ticket not in self.pending:
                raise MusicError("Đã hủy yêu cầu phát nhạc.")

        def checked_room():
            ensure_active()
            room = self.check(interaction)
            perms = room.permissions_for(interaction.guild.me)
            if not (perms.view_channel and perms.connect and perms.speak):
                raise MusicError("Bot cần quyền View Channel, Connect và Speak trong phòng này.")
            return room

        async def join():
            room = checked_room()
            voice = interaction.guild.voice_client
            if not voice:
                voice = await room.connect(timeout=15, self_deaf=True)
            ensure_active()
            self.player.voice = voice
            checked_room()
            if not voice.is_connected():
                raise MusicError("Bot chưa kết nối được với phòng thoại.")

        try:
            # Serialize searches and choices to preserve the incoming command order.
            async with self.requests:
                ensure_active()
                if not enqueue:
                    async with self.connection:
                        await join()
                if isinstance(query, Track):
                    hits = [query]
                    query = query.title
                else:
                    hits = await search.find(query, guild=interaction.guild_id, provider=provider)
                ensure_active()
                track = hits[0]
                exact = normalize(query) in (normalize(track.title), normalize(track.title + " " + track.artist))
                if not exact and track.source_link and len(hits) == 1 and media_link(query) == track.source_link:
                    exact = True
                duplicates = sum(normalize(t.title) == normalize(track.title) for t in hits)
                if track.reference or not exact or duplicates > 1:
                    picker = self.picker = PickSong(hits, interaction.user.id)
                    try:
                        prompt = ("Chọn bản có thể phát. Bản trùng tên có thể khác bản gốc."
                                  if track.reference else "Đây có phải bài bạn muốn nghe? Chọn trong 25 giây.")
                        preview = reference_card(track.reference) if track.reference and all(
                            t.reference == track.reference for t in hits) else None
                        await interaction.edit_original_response(content=prompt, view=picker, embed=preview)
                        await picker.wait()
                        ensure_active()
                        if picker.selected is None:
                            raise MusicError("Hết thời gian chọn bài.")
                        track = picker.selected
                    finally:
                        self.picker = None
                        picker.stop()

                async with self.connection:
                    if enqueue:
                        await join()
                    else:
                        checked_room()
                    self.text_channel = interaction.channel
                    position = self.player.submit(replace(track, requester=interaction.user.id), enqueue)
                if position:
                    return f"Đã thêm **{safe(track.title)}** vào vị trí **{position}** trong hàng chờ."
                return None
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

    async def request(self, interaction, query, enqueue, provider="auto"):
        await interaction.response.defer(thinking=True)
        embed = None
        view = None
        try:
            session = self.session(interaction)
            message = await session.request(interaction, query, enqueue, self.search, provider)
            if message and session.panel:
                await session.refresh()
            else:
                await session.show(interaction, message)
                return
        except NoRecording as exc:
            message = str(exc)
            embed = reference_card(exc.reference, exc.alternatives)
            if allowed(interaction, "upload"):
                view = RecordingMenu(self, interaction.user.id, [exc.reference, *exc.alternatives])
                message = ("**Chỉ tìm thấy thông tin bài hát.** Chọn kết quả bên dưới "
                           "để thêm tệp bạn có quyền phát, rồi bấm **Phát ngay** hoặc **Thêm vào hàng chờ**.")
        except MusicError as exc:
            message = str(exc)
        except TimeoutError:
            message = "Kết nối quá thời gian. Hãy thử lại."
        except Exception:
            log.exception("Không thể phát nhạc.")
            message = "Không thể phát nhạc. Kiểm tra kết nối phòng thoại và FFmpeg."
        await interaction.edit_original_response(content=message, view=view, embed=embed)

    @app_commands.command(name="upload", description="Thêm bản thu bạn có quyền chia sẻ vào thư viện của server")
    @app_commands.guild_only()
    @app_commands.describe(tep="MP3, WAV, FLAC, OGG hoặc Opus, tối đa 64 MiB và 65 phút",
                           lien_ket="Gắn bản thu với một link YouTube hoặc Spotify để phát lại bằng link đó",
                           ten_bai_hat="Bỏ trống để lấy tên tệp", nghe_si="Tên nghệ sĩ", album="Tên album",
                           anh_bia="Ảnh bìa cho bảng phát nhạc, JPG, PNG hoặc WebP tối đa 5 MiB")
    async def upload(self, interaction: discord.Interaction, tep: discord.Attachment,
                     ten_bai_hat: app_commands.Range[str, 1, 100] | None = None,
                     nghe_si: app_commands.Range[str, 1, 100] | None = None,
                     album: app_commands.Range[str, 1, 100] | None = None,
                     anh_bia: discord.Attachment | None = None,
                     lien_ket: app_commands.Range[str, 1, 512] | None = None):
        await self.save_song(interaction, tep, ten_bai_hat, nghe_si, album, anh_bia, lien_ket)

    async def save_song(self, interaction, tep, ten_bai_hat, nghe_si, album, anh_bia, lien_ket):
        await interaction.response.defer(thinking=True, ephemeral=True)
        view = None
        try:
            song = await self.search.library.upload(interaction.guild_id, tep, ten_bai_hat, nghe_si,
                                                    album, anh_bia, link=lien_ket)
            view = UploadedSong(self, interaction.user.id, song)
            message = (f"Đã thêm **{safe(song.title)}** · {safe(song.artist)} · {song.duration} "
                       "vào thư viện server. Vào voice rồi chọn bên dưới.")
            if song.source_link:
                message += " Bạn cũng có thể dùng lại link này với `/play` hoặc `/queue`."
        except MusicError as exc:
            message = str(exc)
        except (discord.HTTPException, TimeoutError):
            message = "Không tải được tệp đính kèm từ Discord. Hãy gửi lại tệp."
        except Exception:
            log.exception("Không thể nhập tệp âm thanh.")
            message = "Không lưu được bản thu. Kiểm tra dung lượng và quyền ghi trên máy chạy bot."
        await interaction.edit_original_response(content=message, view=view,
                                                 allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="play", description="Tìm và phát từ thư viện server hoặc danh mục CC0")
    @app_commands.guild_only()
    @app_commands.choices(nguon=PROVIDERS)
    @app_commands.describe(ten_bai_hat="Tên bài, link video YouTube hoặc bài Spotify",
                           nguon="Nguồn tìm theo tên. Tự động ưu tiên bản thu của server.")
    async def play(self, interaction: discord.Interaction, ten_bai_hat: app_commands.Range[str, 1, 512],
                   nguon: str = "auto"):
        await self.request(interaction, ten_bai_hat, False, nguon)

    @app_commands.command(name="queue", description="Thêm bài vào cuối hàng chờ hoặc xem danh sách")
    @app_commands.guild_only()
    @app_commands.choices(nguon=PROVIDERS)
    @app_commands.describe(ten_bai_hat="Tên bài, link YouTube hoặc Spotify. Bỏ trống để xem hàng chờ",
                           nguon="Nguồn tìm theo tên. Tự động ưu tiên bản thu của server.")
    async def queue(self, interaction: discord.Interaction,
                    ten_bai_hat: app_commands.Range[str, 1, 512] | None = None, nguon: str = "auto"):
        if ten_bai_hat is None:
            session = self.session(interaction)
            try:
                session.check(interaction)
            except MusicError:
                await interaction.response.send_message(session.player.summary(), ephemeral=True)
                return
            if not session.player.current:
                await interaction.response.send_message("Chưa phát nhạc. Dùng /play để bắt đầu.", ephemeral=True)
                return
            await interaction.response.defer(thinking=True)
            await session.show(interaction)
        else:
            await self.request(interaction, ten_bai_hat, True, nguon)

    @play.autocomplete("ten_bai_hat")
    @queue.autocomplete("ten_bai_hat")
    async def suggest(self, interaction: discord.Interaction, current: str):
        songs = await self.search.suggest(current, interaction.guild_id, getattr(interaction.namespace, "nguon", None) or "auto")
        return [app_commands.Choice(name=f"{t.title} · {track_details(t)}"[:100], value=t.title)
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
        await session.refresh()

    @app_commands.command(name="stop", description="Dừng nhạc và xóa hàng chờ, vẫn ở lại phòng thoại")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        session = self.session(interaction)
        try:
            session.check(interaction)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        session.clear(keep_voice=True)
        await interaction.response.send_message(
            "Đã dừng nhạc và xóa hàng chờ. Bot chỉ tự rời khi phòng không có người trong 5 phút liên tục.")

    @commands.Cog.listener()
    async def on_guild_remove(self, guild):
        session = self.sessions.pop(guild.id, None)
        if session:
            session.clear()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        session = self.sessions.get(member.guild.id)
        if not session or before.channel == after.channel:
            return
        if member.id == self.bot.user.id:
            session.empty_since = None
            if after.channel:
                session.room_expired(after.channel, time.monotonic())
            elif session.player.voice and not member.guild.me.voice:
                session.clear()
            return
        voice = member.guild.voice_client
        if not voice or member.bot:
            return
        # Even a brief return between polling ticks breaks the empty interval.
        if after.channel == voice.channel:
            session.empty_since = None
        elif before.channel == voice.channel:
            session.room_expired(voice.channel, time.monotonic())

    @tasks.loop(seconds=1)
    async def check_idle(self):
        for guild_id, session in list(self.sessions.items()):
            guild = self.bot.get_guild(guild_id)
            if not guild or session.connection.locked():
                continue
            voice = guild.voice_client
            if not voice:
                if session.player.voice:
                    session.clear()
                continue
            try:
                if voice.is_connected() and session.room_expired(voice.channel, time.monotonic()):
                    await session.disconnect(guild)
            except Exception:
                log.exception("Lỗi kiểm tra phòng thoại %s", guild_id)

    @check_idle.before_loop
    async def before_idle(self):
        await self.bot.wait_until_ready()
