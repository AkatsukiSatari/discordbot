import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.access import allowed
from music.player import Player, safe
from music.search import MusicError, NoRecording, Search, Track, normalize

log = logging.getLogger(__name__)


class PickSong(discord.ui.View):
    def __init__(self, tracks: list[Track], owner: int):
        super().__init__(timeout=25)
        self.owner = owner
        self.selected = None
        menu = discord.ui.Select(
            placeholder="Chọn một bài trong 25 giây",
            options=[discord.SelectOption(label=t.title[:100], description=" · ".join(filter(None, (t.duration, t.artist)))[:100],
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


def reference_card(ref):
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
    return card


def music_card(player):
    track = player.current
    if not track:
        return discord.Embed(title="Đã hết nhạc", description="Dùng /play để chọn bài mới.", colour=0x5865F2)
    paused = player.voice.is_paused()
    card = discord.Embed(title=track.title[:256], url=track.page,
                         description=safe(track.artist), colour=0xF1B54A if paused else 0x28B58C)
    card.set_author(name="Ⅱ  TẠM DỪNG" if paused else "▶  ĐANG PHÁT")
    if track.cover:
        card.set_thumbnail(url=track.cover)
    elif track.reference and track.reference.cover:
        card.set_thumbnail(url=track.reference.cover)
    if track.album:
        card.add_field(name="Album", value=safe(track.album), inline=False)
    if track.duration:
        card.add_field(name="Thời lượng", value=str(track.duration)[:32])
    card.add_field(name="Lặp bài", value="Bật" if player.looping else "Tắt")
    if track.reference:
        card.add_field(name="Tra cứu", value=f"[{safe(track.reference.title)}]({track.reference.link})")
    rows = [f"{n}. {safe(t.title)[:90]}" for n, t in enumerate(player.queue, 1) if n <= 8]
    if len(player.queue) > 8:
        rows.append(f"… và {len(player.queue)-8} bài nữa")
    card.add_field(name=f"Hàng chờ · {len(player.queue)}", value="\n".join(rows) or "Thêm bài bằng /queue", inline=False)
    note = "Ảnh từ link tra cứu • " if not track.cover and track.reference and track.reference.cover else ""
    card.set_footer(text=note + "Bản phát CC0 • Nhấn tên bài để xem nguồn • /queue để mở lại điều khiển")
    return card


class Controls(discord.ui.View):
    def __init__(self, session):
        super().__init__(timeout=1800)
        self.session = session
        p = session.player
        self.track = p.current
        for action, label, permission in [
            ("pause", "Pause", "play"), ("resume", "Resume", "play"),
            ("skip", "Skip", "play"), ("loop", "Loop", "loop"), ("stop", "Stop", "stop")
        ]:
            style = discord.ButtonStyle.secondary
            if action == "stop":
                style = discord.ButtonStyle.danger
            elif action == "loop" and p.looping:
                style = discord.ButtonStyle.success
            button = discord.ui.Button(label=label, style=style)
            if action in ("pause", "resume"):
                button.disabled = p.voice.is_paused() == (action == "pause")

            async def click(i, action=action, permission=permission):
                await self.control(i, action, permission)

            button.callback = click
            self.add_item(button)
        if len(p.queue) > 8:
            pages = discord.ui.Select(placeholder="Xem thêm trong hàng chờ", row=1, options=[
                discord.SelectOption(label=f"Bài {start+1} – {min(start+10, len(p.queue))}", value=str(start))
                for start in range(0, len(p.queue), 10)
            ])

            async def browse(i):
                if session.controls is not self or not allowed(i, "queue"):
                    await i.response.send_message("Mở lại /queue để kiểm tra quyền và hàng chờ.", ephemeral=True)
                    return
                start = int(i.data["values"][0])
                items = list(p.queue)[start:start+10]
                rows = [f"{n}. {safe(t.title)[:120]}" for n, t in enumerate(items, start+1)]
                await i.response.send_message("\n".join(rows) or "Trang này đã trống.", ephemeral=True)

            pages.callback = browse
            self.add_item(pages)

    async def control(self, i, action, permission):
        s = self.session
        p = s.player
        try:
            if s.controls is not self or p.current is not self.track:
                raise MusicError("Bảng đã cũ. Mở lại bằng /queue.")
            if not allowed(i, permission):
                raise MusicError(f"Bạn chưa có quyền dùng /{permission}.")
            s.check(i)
            if action == "stop":
                await i.response.defer()
                await s.disconnect(i.guild)
                return
            if action == "skip":
                p.skip()
                await i.response.defer()
                return
            if action == "loop":
                p.toggle()
            elif action == "pause":
                p.voice.pause()
            else:
                p.voice.resume()
            await i.response.defer()
            await s.refresh()
        except MusicError as exc:
            await i.response.send_message(str(exc), ephemeral=True)


class Session:
    def __init__(self):
        self.text_channel = None
        self.room = None
        self.player = Player(self.notify, changed=self.changed)
        self.panel = self.controls = None
        self.updates = asyncio.Lock()
        self.requests = asyncio.Lock()
        self.connection = asyncio.Lock()
        self.pending = set()
        self.picker = None

    def changed(self):
        if self.panel:
            asyncio.create_task(self.refresh())

    async def refresh(self):
        async with self.updates:
            if self.panel:
                if self.controls:
                    self.controls.stop()
                self.controls = Controls(self) if self.player.current else None
                try:
                    await self.panel.edit(embed=music_card(self.player), view=self.controls)
                except discord.NotFound:
                    self.panel = None
                except discord.HTTPException:
                    log.warning("Không cập nhật được bảng nhạc.")

    async def show(self, interaction, content=None):
        async with self.updates:
            if self.controls:
                self.controls.stop()
            old = self.panel
            self.controls = Controls(self) if self.player.current else None
            msg = await interaction.edit_original_response(content=content, embed=music_card(self.player),
                                                           view=self.controls)
            self.panel = interaction.channel.get_partial_message(msg.id)
            if old:
                try:
                    await old.edit(content="Đã chuyển bảng điều khiển sang tin nhắn mới.", embed=None, view=None)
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

    def clear(self):
        # Invalidate queued requests, including a late response after /stop.
        self.pending.clear()
        if self.picker:
            self.picker.stop()
        self.player.reset()
        if self.controls:
            self.controls.stop()
        self.controls = None
        panel, self.panel = self.panel, None
        if panel:
            async def close():
                try:
                    await panel.edit(content="Đã dừng phát và xóa hàng chờ.", embed=None, view=None)
                except discord.HTTPException:
                    pass
            asyncio.create_task(close())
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
                if track.reference or (len(hits) > 1 and normalize(track.title) != normalize(query)):
                    picker = self.picker = PickSong(hits, interaction.user.id)
                    try:
                        prompt = ("Chọn bản CC0 khớp tên. Bản thu có thể khác link gốc."
                                  if track.reference else "Bạn muốn nghe bài nào?")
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

    async def request(self, interaction, query, enqueue):
        await interaction.response.defer(thinking=True)
        embed = None
        try:
            session = self.session(interaction)
            message = await session.request(interaction, query, enqueue, self.search)
            if message and session.panel:
                await session.refresh()
            else:
                await session.show(interaction, message)
                return
        except NoRecording as exc:
            message = str(exc)
            embed = reference_card(exc.reference)
        except MusicError as exc:
            message = str(exc)
        except TimeoutError:
            message = "Kết nối quá thời gian. Hãy thử lại."
        except Exception:
            log.exception("Không thể phát nhạc.")
            message = "Không thể phát nhạc. Kiểm tra kết nối phòng thoại và FFmpeg."
        await interaction.edit_original_response(content=message, view=None, embed=embed)

    @app_commands.command(name="play", description="Tìm bài trên Internet và phát ngay trong phòng thoại")
    @app_commands.guild_only()
    @app_commands.describe(ten_bai_hat="Tên bài, link video YouTube hoặc bài Spotify để đối chiếu bản CC0")
    async def play(self, interaction: discord.Interaction, ten_bai_hat: app_commands.Range[str, 1, 512]):
        await self.request(interaction, ten_bai_hat, False)

    @app_commands.command(name="queue", description="Thêm bài vào cuối hàng chờ hoặc xem danh sách")
    @app_commands.guild_only()
    @app_commands.describe(ten_bai_hat="Tên bài, link YouTube hoặc Spotify. Bỏ trống để xem hàng chờ")
    async def queue(self, interaction: discord.Interaction,
                    ten_bai_hat: app_commands.Range[str, 1, 512] | None = None):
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
        await session.refresh()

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
