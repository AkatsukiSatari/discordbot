"""Per-guild audio imported only from Discord attachment bytes."""
import asyncio
import hashlib
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

from music.search import MusicError, Track, normalize

FORMATS = {".mp3": "mp3", ".wav": "wav", ".ogg": "ogg", ".opus": "ogg", ".flac": "flac"}
MAX_UPLOAD = 25 * 1024**2
MAX_BYTES = 1024**3
MAX_TRACKS = 500
MAX_SECONDS = 1800


def convert(data: bytes, fmt: str) -> tuple[bytes, str]:
    # No filenames, network access or external playlists in the input decoder.
    args = [get_ffmpeg_exe(), "-hide_banner", "-loglevel", "quiet", "-xerror",
            "-protocol_whitelist", "pipe", "-f", fmt, "-i", "pipe:0",
            "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
            "-ac", "2", "-ar", "48000", "-c:a", "libopus", "-b:a", "128k",
            "-t", str(MAX_SECONDS + 1), "-progress", "pipe:2", "-f", "ogg", "pipe:1"]
    try:
        result = subprocess.run(args, input=data, capture_output=True, timeout=90,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise MusicError("Xử lý tệp quá lâu. Hãy thử bản thu ngắn hơn.") from None
    times = re.findall(rb"out_time_us=(\d+)", result.stderr)
    if result.returncode or not times or not result.stdout.startswith(b"OggS"):
        raise MusicError("Không đọc được âm thanh. Kiểm tra định dạng và nội dung tệp.")
    seconds = round(int(times[-1]) / 1_000_000)
    if not 1 <= seconds <= MAX_SECONDS:
        raise MusicError("Bản thu cần dài từ 1 giây đến 30 phút.")
    return result.stdout, f"{seconds // 60}:{seconds % 60:02d}"


def save_audio(path, audio):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        temp = Path(stage) / "audio.ogg"
        temp.write_bytes(audio)
        temp.replace(path)


class Library:
    def __init__(self, db: sqlite3.Connection, root: Path):
        self.root = root
        self.db = db
        self.busy = asyncio.Lock()
        db.execute("""
            CREATE TABLE IF NOT EXISTS music_uploads (
                guild INTEGER NOT NULL, digest TEXT NOT NULL, title TEXT NOT NULL,
                artist TEXT NOT NULL, album TEXT NOT NULL, duration TEXT NOT NULL,
                size INTEGER NOT NULL, PRIMARY KEY (guild,digest)
            )
        """)

    def tracks(self, guild):
        rows = self.db.execute(
            "SELECT digest,title,artist,album,duration FROM music_uploads WHERE guild=? ORDER BY rowid DESC",
            (guild,))
        result = []
        for digest, title, artist, album, duration in rows:
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                continue
            path = self.root / str(guild) / (digest + ".ogg")
            if path.is_file():
                result.append(Track(title, artist, "", "", album, duration, local_path=path))
        return result

    async def upload(self, guild, attachment, title=None, artist=None, album=None):
        filename = Path(attachment.filename)
        fmt = FORMATS.get(filename.suffix.lower())
        if not fmt:
            raise MusicError("Chọn tệp MP3, WAV, FLAC, OGG hoặc Opus.")
        if not 0 < attachment.size <= MAX_UPLOAD:
            raise MusicError("Tệp trống hoặc vượt quá 25 MiB.")
        title = " ".join((title or filename.stem).split())
        if not normalize(title) or len(title) > 100:
            raise MusicError("Nhập tên bài có chữ hoặc số, tối đa 100 ký tự.")
        artist = " ".join((artist or "").split()) or "Thư viện server"
        album = " ".join((album or "").split())
        if self.busy.locked():
            raise MusicError("Bot đang nhập một tệp khác. Hãy thử lại sau ít phút.")
        async with self.busy:
            data = await asyncio.wait_for(attachment.read(), timeout=45)
            if len(data) != attachment.size:
                raise MusicError("Tệp nhận được không đầy đủ. Hãy thử lại.")
            digest = hashlib.sha256(data).hexdigest()
            path = self.root / str(guild) / (digest + ".ogg")
            existing = self.db.execute("SELECT title FROM music_uploads WHERE guild=? AND digest=?",
                                       (guild, digest)).fetchone()
            if existing and path.is_file():
                raise MusicError(f"Tệp này đã có trong thư viện với tên «{existing[0]}».")
            count, used = self.db.execute(
                "SELECT COUNT(*),COALESCE(SUM(size),0) FROM music_uploads WHERE guild=? AND digest<>?",
                (guild, digest)).fetchone()
            if count >= MAX_TRACKS:
                raise MusicError("Thư viện server đã đủ 500 bài.")
            audio, duration = await asyncio.to_thread(convert, data, fmt)
            if used + len(audio) > MAX_BYTES:
                raise MusicError("Thư viện server sẽ vượt quá 1 GiB.")
            await asyncio.to_thread(save_audio, path, audio)
            try:
                with self.db:
                    self.db.execute(
                        "INSERT OR REPLACE INTO music_uploads VALUES(?,?,?,?,?,?,?)",
                        (guild, digest, title, artist, album, duration, len(audio)))
            except sqlite3.Error:
                path.unlink(missing_ok=True)
                raise
            return Track(title, artist, "", "", album, duration, local_path=path)
