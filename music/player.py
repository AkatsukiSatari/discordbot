import asyncio
import logging
import random
import time
from collections import deque
from collections.abc import Callable

import discord
from imageio_ffmpeg import get_ffmpeg_exe

from music.search import MusicError, Track

log = logging.getLogger(__name__)


class Stream(discord.FFmpegOpusAudio):
    """Report unusable input even when FFmpeg exits without an error code."""

    def __init__(self, track: Track):
        self.frames = 0
        source = track.url
        options = "-nostdin -protocol_whitelist https,tls,tcp -rw_timeout 10000000 -tls_verify 1"
        if track.local_path is not None:
            if not track.local_path.is_file():
                raise MusicError("Bản thu đã bị gỡ khỏi thư viện server.")
            source = str(track.local_path)
            options = "-nostdin -protocol_whitelist file -f ogg"
        super().__init__(
            source, executable=get_ffmpeg_exe(), before_options=options,
            codec="opus" if track.local_path else None,
            options="-vn -loglevel error",
        )

    def cleanup(self):
        # discord.py 2.7 drops its stdout handle when FFmpeg already exited.
        output = getattr(self, "_stdout", None)
        try:
            super().cleanup()
        finally:
            if output and not output.closed:
                output.close()

    def read(self) -> bytes:
        data = super().read()
        while data.startswith((b"OpusHead", b"OpusTags")):
            data = super().read()
        if data:
            self.frames += 1
        elif not self.frames:
            raise RuntimeError("Không nhận được dữ liệu âm thanh.")
        return data


class Player:
    """One player per guild. All mutations run on the Discord event loop."""

    def __init__(self, notify: Callable[[str], None], source=Stream, *, changed=None):
        self.notify = notify
        self.changed = changed
        self.source = source
        self.current: Track | None = None
        self.queue: deque[Track] = deque()
        self.history: deque[Track] = deque(maxlen=50)
        self.position = 0
        self.looping = False
        self.voice: discord.VoiceClient | None = None
        self.idle_since = time.monotonic()
        self.empty_since: float | None = None
        self._generation = 0
        self._retry = False

    def _play(self, track: Track, retry=False):
        if not self.voice or not self.voice.is_connected():
            raise MusicError("Bot chưa kết nối được với phòng thoại.")
        audio = self.source(track)
        self._generation += 1
        generation = self._generation
        event_loop = asyncio.get_running_loop()

        def finished(error):
            # discord.py runs the audio callback on a separate thread.
            if not event_loop.is_closed():
                event_loop.call_soon_threadsafe(self._finished, generation, error)

        try:
            self.voice.stop()
            self.voice.play(audio, after=finished)
        except Exception:
            audio.cleanup()
            self.current = None
            self.looping = False
            self.idle_since = time.monotonic()
            raise
        self.current = track
        self._retry = retry

    def submit(self, track: Track, enqueue: bool) -> int:
        if enqueue and self.current:
            if len(self.queue) >= 100:
                raise MusicError("Hàng chờ đã đủ 100 bài.")
            self.queue.append(track)
            return len(self.queue)
        previous = self.current
        self._play(track)
        if previous:
            self.history.append(previous)
        self.position += 1
        self.looping = False
        return 0

    def previous(self):
        if not self.current or not self.history:
            raise MusicError("Chưa có bài trước trong phiên này.")
        if len(self.queue) >= 100:
            raise MusicError("Hàng chờ đã đầy, không còn chỗ giữ bài hiện tại.")
        current = self.current
        self._play(self.history[-1])
        self.history.pop()
        self.queue.appendleft(current)
        self.position -= 1
        self.looping = False

    def replay(self):
        if not self.current:
            raise MusicError("Chưa có bài nào đang phát.")
        self._play(self.current)

    def shuffle(self):
        if len(self.queue) < 2:
            raise MusicError("Cần ít nhất 2 bài trong hàng chờ để trộn.")
        original = list(self.queue)
        random.shuffle(self.queue)
        if list(self.queue) == original:
            self.queue.rotate(1)

    def toggle(self) -> bool:
        if not self.current:
            raise MusicError("Chưa có bài nào đang phát.")
        self.looping = not self.looping
        return self.looping

    def skip(self):
        if not self.current or not self.voice:
            raise MusicError("Chưa có bài nào đang phát.")
        self.looping = False
        self.voice.stop()
        self._finished(self._generation, None)

    def _finished(self, generation: int, error: Exception | None):
        if generation != self._generation or not self.current:
            return
        if not self.voice or not self.voice.is_connected():
            self.reset()
            return
        previous = self.current
        if error:
            log.warning("Lỗi phát %s: %s", previous.title, error)
        if (error and not self._retry) or (not error and self.looping):
            try:
                self._play(previous, retry=bool(error))
                return
            except Exception:
                log.exception("Không thể phát lại.")
                error = MusicError("Không thể phát lại.")
        if error:
            self.notify(f"Không phát được **{safe(previous.title)}**, đã bỏ qua.")
        else:
            self.history.append(previous)
        self.looping = False
        self.current = None
        while self.queue:
            track = self.queue.popleft()
            try:
                self._play(track)
            except Exception:
                log.exception("Không thể mở bài tiếp theo.")
                self.notify(f"Đã bỏ qua **{safe(track.title)}** do lỗi phát.")
                continue
            self.position += 1
            if self.changed:
                self.changed()
            else:
                self.notify(now_playing(track))
            return
        self.idle_since = time.monotonic()
        if self.changed:
            self.changed()

    def reset(self):
        self._generation += 1
        self.queue.clear()
        self.history.clear()
        self.position = 0
        self.current = None
        self.looping = False
        self.empty_since = None
        self.idle_since = time.monotonic()
        if self.voice:
            self.voice.stop()
            self.voice = None

    def expired(self, empty: bool, now: float) -> bool:
        if not empty:
            self.empty_since = None
        elif self.empty_since is None:
            self.empty_since = now
        return ((self.empty_since is not None and now - self.empty_since >= 60)
                or (not self.current and now - self.idle_since >= 60))

    def summary(self) -> str:
        if not self.current:
            return "Chưa có bài nào đang phát."
        rows = [now_playing(self.current), f"Lặp bài hiện tại — {'bật' if self.looping else 'tắt'}",
                f"**Hàng chờ ({len(self.queue)})**"]
        for n, track in enumerate(self.queue, start=1):
            row = f"{n}. {safe(track.title)}"
            if sum(map(len, rows)) + len(rows) + len(row) > 1860:
                rows.append(f"… và {len(self.queue) - n + 1} bài nữa.")
                break
            rows.append(row)
        return "\n".join(rows)


def safe(text: str) -> str:
    return discord.utils.escape_markdown(discord.utils.escape_mentions(text[:120]))


def now_playing(track: Track) -> str:
    source = "Thư viện server" if track.local_path else f"[Nguồn]({track.page})"
    return f"🎵 Đang phát **{safe(track.title)}** · {safe(track.artist)} · {source}"
