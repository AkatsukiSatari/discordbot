"""Discord Components V2 now-playing panel and private music menus."""
import asyncio
from dataclasses import replace
from pathlib import Path

import discord
from discord import ui

from cogs.access import allowed
from music.player import safe
from music.search import MusicError

GOLD = 0xD9B547
DEFAULT_COVER = Path(__file__).resolve().parents[1] / "music" / "wingsbeat.jpg"


def notice(message):
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(ui.TextDisplay(message), accent_colour=GOLD))
    return view


def check(session, interaction, permission):
    if not allowed(interaction, permission):
        raise MusicError(f"Bạn chưa có quyền dùng /{permission}.")
    session.check(interaction)


class PrivateMenu(ui.View):
    def __init__(self, session, owner):
        super().__init__(timeout=180)
        self.session = session
        self.playback_id = session.playback_id
        self.owner = owner

    async def interaction_check(self, i):
        try:
            if self.owner != i.user.id or self.session.playback_id != self.playback_id:
                raise MusicError("Menu không còn khả dụng. Hãy mở lại từ bảng nhạc.")
            check(self.session, i, self.permission)
            return True
        except MusicError as exc:
            await i.response.send_message(str(exc), ephemeral=True)
            return False


class TrackList(PrivateMenu):
    """Snapshot pages stay stable while other listeners edit the live queue."""
    permission = "queue"

    def __init__(self, session, owner, tracks, title, *, enqueue=False):
        super().__init__(session, owner)
        self.tracks = list(tracks)
        self.title = title
        self.page = 0
        if not enqueue:
            self.remove_item(self.add)
        self.update_page()

    def update_page(self):
        start = self.page * 10
        end = min(start + 10, len(self.tracks))
        self.back.disabled = start == 0
        self.forward.disabled = end == len(self.tracks)
        self.add.options = [
            discord.SelectOption(label=self.tracks[j].title[:100], value=str(j),
                                 description=self.tracks[j].artist[:100])
            for j in range(start, end)
        ]
        rows = []
        for n, t in enumerate(self.tracks[start:end], start + 1):
            who = f" · <@{t.requester}>" if t.requester else ""
            rows.append(f"**{n:02d}**  {safe(t.title)[:140]} · {safe(t.artist)[:90]}{who}")
        self.embed = discord.Embed(title=self.title, description="\n".join(rows), colour=GOLD)
        self.embed.set_footer(text=f"Trang {self.page+1}/{(len(self.tracks)+9)//10} · {len(self.tracks)} bài")

    @ui.select(placeholder="Chọn bài để thêm vào hàng chờ", row=0)
    async def add(self, i, menu):
        track = self.tracks[int(i.data["values"][0])]
        p = self.session.player
        if not p.current or (track.local_path and not track.local_path.is_file()):
            await i.response.send_message("Bản thu hoặc phiên phát không còn khả dụng.", ephemeral=True)
            return
        try:
            pos = p.submit(replace(track, requester=i.user.id), True)
        except MusicError as exc:
            await i.response.send_message(str(exc), ephemeral=True)
            return
        await i.response.send_message(f"Đã thêm **{safe(track.title)}** vào vị trí {pos}.", ephemeral=True)
        await self.session.refresh()

    @ui.button(label="Trước", row=1)
    async def back(self, i, button):
        self.page = max(0, self.page - 1)
        self.update_page()
        await i.response.edit_message(embed=self.embed, view=self)

    @ui.button(label="Sau", row=1)
    async def forward(self, i, button):
        self.page = min((len(self.tracks)-1)//10, self.page + 1)
        self.update_page()
        await i.response.edit_message(embed=self.embed, view=self)


class Playlists(PrivateMenu):
    permission = "queue"

    @ui.select(placeholder="Chọn danh sách", options=[
        discord.SelectOption(label="Đã phát trong phiên", value="history"),
        discord.SelectOption(label="Thư viện server", value="library"),
        discord.SelectOption(label="FreePD", value="freepd"),
        discord.SelectOption(label="Open Goldberg Variations", value="goldberg"),
        discord.SelectOption(label="Open Well-Tempered Clavier", value="clavier"),
    ])
    async def pick(self, i, menu):
        key = i.data["values"][0]
        title = next(o.label for o in menu.options if o.value == key)
        await i.response.defer()
        search = i.client.get_cog("Music").search
        if key == "history":
            tracks = list(reversed(self.session.player.history))
        elif key == "library":
            tracks = search.local(i.guild_id)
        else:
            def collection(t):
                if t.artist.startswith("FreePD"):
                    return "freepd"
                return "clavier" if "Clavier" in t.album else "goldberg"
            tracks = [t for t in await search.catalogue() if collection(t) == key]
        if not tracks or self.playback_id != self.session.playback_id:
            await i.followup.send("Danh sách đang trống hoặc phiên phát đã kết thúc.", ephemeral=True)
            return
        view = TrackList(self.session, self.owner, tracks, title, enqueue=True)
        await i.edit_original_response(content=None, embed=view.embed, view=view)
        self.stop()


class Browse(ui.Modal):
    def __init__(self, session, owner):
        super().__init__(title="Tìm bài để thêm vào hàng chờ", timeout=180)
        self.owner, self.session, self.playback_id = owner, session, session.playback_id
        self.query = ui.TextInput(placeholder="Tên bài, link YouTube hoặc Spotify", max_length=512)
        self.add_item(ui.Label(text="Tên hoặc liên kết", component=self.query))

    async def on_submit(self, i):
        try:
            if self.owner != i.user.id or self.session.playback_id != self.playback_id:
                raise MusicError("Phiên phát đã thay đổi. Mở lại /queue.")
            check(self.session, i, "queue")
        except MusicError as exc:
            await i.response.send_message(str(exc), ephemeral=True)
            return
        await i.client.get_cog("Music").request(i, self.query.value, True)


class Settings(PrivateMenu):
    permission = "play"

    def __init__(self, session, owner):
        super().__init__(session, owner)
        self.cover.label = "Ẩn ảnh bìa" if session.show_cover else "Hiện ảnh bìa"
        self.up_next.label = "Ẩn bài kế tiếp" if session.show_next else "Hiện bài kế tiếp"

    async def update(self, i):
        self.stop()
        await i.response.edit_message(content="Đã cập nhật bảng phát chung.", view=None)
        await self.session.refresh()

    @ui.button(label="Ảnh bìa")
    async def cover(self, i, button):
        self.session.show_cover = not self.session.show_cover
        await self.update(i)

    @ui.button(label="Bài kế tiếp")
    async def up_next(self, i, button):
        self.session.show_next = not self.session.show_next
        await self.update(i)


def music_card(player):
    track = player.current
    if not track:
        return discord.Embed(title="Đã hết nhạc", description="Dùng /play để chọn bài mới.", colour=0x5865F2)
    paused = player.voice.is_paused()
    card = discord.Embed(title=safe(track.title)[:256], url=track.page or None,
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
    source = "Thư viện server" if track.local_path else "Bản phát CC0 • Nhấn tên bài để xem nguồn"
    card.set_footer(text=f"{note}{source} • /queue để mở lại điều khiển")
    return card


class Controls(ui.LayoutView):
    def __init__(self, session, image_url, note=None):
        super().__init__(timeout=70 * 60)
        self.session = session
        p = session.player
        track = self.track = p.current
        paused = p.voice.is_paused()
        self.buttons = {}
        box = ui.Container(accent_colour=GOLD)
        who = f"<@{track.requester}>" if track.requester else "Wingsbeat"
        header = f"`{p.position:02d}` · {who}"
        if paused:
            header += "  ·  **Tạm dừng**"
        if p.looping:
            header += "  ·  🔂"
        box.add_item(ui.TextDisplay(header))
        if image_url:
            box.add_item(ui.MediaGallery(discord.MediaGalleryItem(
                image_url, description=f"Ảnh bìa · {track.title}"[:200])))
        subtitle = track.duration or ("Thư viện server" if track.local_path else "CC0")
        if session.show_next and p.queue:
            subtitle += f"  ·  Tiếp theo: {safe(p.queue[0].title)}"
        box.add_item(ui.TextDisplay(f"## {safe(track.title)}\n{safe(track.artist)}\n-# {subtitle}"))
        if note:
            box.add_item(ui.TextDisplay(note))
        box.add_item(ui.Separator())
        self.transport = ui.ActionRow(
            self.button("shuffle", "🔀", disabled=len(p.queue) < 2),
            self.button("previous", "⏮️", disabled=not p.history or len(p.queue) >= 100),
            self.button("resume" if paused else "pause", "▶️" if paused else "⏸️"),
            self.button("skip", "⏭️"),
            self.button("queue", "📋"),
        )
        box.add_item(self.transport)
        self.options = ui.Select(placeholder="Player options", options=[
            discord.SelectOption(label="Tắt lặp" if p.looping else "Lặp bài hiện tại", value="loop", emoji="🔂"),
            discord.SelectOption(label="Phát lại từ đầu", value="replay", emoji="🔄"),
            discord.SelectOption(label="Chi tiết bài đang phát", value="details", emoji="🎵"),
            discord.SelectOption(label="Dừng và xóa hàng chờ, giữ kết nối", value="stop", emoji="⏹️"),
        ])
        self.options.callback = self.select_option
        box.add_item(ui.ActionRow(self.options))
        link = track.reference.link if track.reference else track.source_link or track.page
        external = (ui.Button(label="Player", url=link) if link else
                    self.button("details", None, "Player"))
        box.add_item(ui.ActionRow(
            self.button("playlists", "🗂️", "Playlists"),
            self.button("browse", "🔎", "Browse"),
            external,
            self.button("settings", "⚙️"),
        ))
        self.add_item(box)

    def button(self, action, emoji, label=None, *, disabled=False):
        button = ui.Button(label=label, emoji=emoji, disabled=disabled)
        async def click(i):
            await self.control(i, action)
        button.callback = click
        self.buttons[action] = button
        return button

    async def select_option(self, i):
        await self.control(i, i.data["values"][0])

    async def control(self, i, action):
        s = self.session
        p = s.player
        try:
            if s.controls is not self or p.current is not self.track or self.is_finished():
                raise MusicError("Bảng đã cũ. Mở lại bằng /queue.")
            permission = {"shuffle": "queue", "queue": "queue", "playlists": "queue",
                          "browse": "queue", "details": "queue", "loop": "loop", "stop": "stop"}
            check(s, i, permission.get(action, "play"))
            if action == "queue":
                if not p.queue:
                    raise MusicError("Hàng chờ đang trống. Nhấn Browse để thêm một bài.")
                view = TrackList(s, i.user.id, p.queue, "Hàng chờ")
                await i.response.send_message(embed=view.embed, view=view, ephemeral=True,
                                              allowed_mentions=discord.AllowedMentions.none())
                return
            if action == "playlists":
                await i.response.send_message("Chọn danh sách để thêm bài vào hàng chờ.",
                                              view=Playlists(s, i.user.id), ephemeral=True)
                return
            if action == "browse":
                await i.response.send_modal(Browse(s, i.user.id))
                return
            if action == "settings":
                await i.response.send_message("Hiển thị trên bảng chung trong phiên này",
                                              view=Settings(s, i.user.id), ephemeral=True)
                return
            if action == "details":
                await i.response.send_message(embed=music_card(p), ephemeral=True)
                return
            if action == "stop":
                s.clear(keep_voice=True)
                await i.response.defer()
                return
            if action == "skip":
                p.skip()  # Player.changed refreshes the panel after advancing.
                await i.response.defer()
                return
            operations = {"pause": p.voice.pause, "resume": p.voice.resume,
                          "loop": p.toggle, "replay": p.replay, "shuffle": p.shuffle,
                          "previous": p.previous}
            if action not in operations:
                raise MusicError("Thao tác không hợp lệ.")
            operations[action]()
            await i.response.defer()
            await s.refresh()
        except MusicError as exc:
            await i.response.send_message(str(exc), ephemeral=True)


def artwork(track, can_attach, avatar):
    local = track.local_path.with_suffix(".jpg") if track.local_path else None
    if local and can_attach:
        try:
            return "attachment://cover.jpg", [discord.File(local, filename="cover.jpg")]
        except OSError:
            pass
    remote = track.cover or (track.reference.cover if track.reference else "")
    if remote:
        return remote, []
    if can_attach and DEFAULT_COVER.is_file():
        return "attachment://cover.jpg", [discord.File(DEFAULT_COVER, filename="cover.jpg")]
    return avatar, []
