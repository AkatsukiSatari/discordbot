"""Search online catalogues. Only trusted sources construct playback URLs."""
import asyncio
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp

log = logging.getLogger(__name__)
REV = "cf011c7016595833b550a88ff127f089188b25f8"
FREEPD = f"https://api.github.com/repos/0lhi/FreePD/git/trees/{REV}?recursive=1"
GOLDBERG = "https://archive.org/metadata/OpenGoldbergVariations"


class MusicError(Exception):
    """Thông báo có thể hiển thị trực tiếp cho người dùng."""


@dataclass(frozen=True)
class Track:
    title: str
    artist: str
    url: str
    page: str


def normalize(value: str) -> str:
    clean = unicodedata.normalize("NFKD", value.casefold().replace("đ", "d"))
    clean = "".join(c for c in clean if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", clean))


def freepd(data: dict) -> list[Track]:
    # This exact snapshot carries the CC0 dedication in LICENSE.
    if data.get("sha") != REV or data.get("truncated"):
        raise ValueError("Sai phiên bản danh mục FreePD")
    tracks = []
    for item in data["tree"]:
        path = item["path"]
        if item["type"] != "blob" or not path.lower().endswith(".mp3"):
            continue
        genre, _, name = path.rpartition("/")
        encoded = quote(path)
        tracks.append(Track(
            name[:-4], f"FreePD · {genre}",
            f"https://raw.githubusercontent.com/0lhi/FreePD/{REV}/{encoded}",
            f"https://github.com/0lhi/FreePD/blob/{REV}/{encoded}",
        ))
    return tracks


def goldberg(data: dict) -> list[Track]:
    meta = data["metadata"]
    if (meta["identifier"] != "OpenGoldbergVariations"
            or meta["creator"] != "Kimiko Ishizaka"
            or meta["licenseurl"].replace("http:", "https:").rstrip("/") !=
            "https://creativecommons.org/publicdomain/zero/1.0"):
        raise ValueError("Không xác nhận được bản thu CC0")
    return [
        Track("Aria da Capo e Fine" if f.get("track") == "31"
              else re.sub(r"^.*\(Piano\) - \d+ ", "", f["title"]),
              "Bach · Kimiko Ishizaka · Goldberg Variations",
              "https://archive.org/download/OpenGoldbergVariations/" + quote(f["name"], safe=""),
              "https://archive.org/details/OpenGoldbergVariations")
        for f in data["files"]
        if f.get("creator") == meta["creator"] and f.get("title")
        and f["name"].startswith(("Kimiko Ishizaka - J.S. Bach- -Open- Goldberg",
                                  "KimikoIshizaka-J.s.Bach--open-GoldbergVariations"))
        and f["name"].endswith(".mp3") and "/" not in f["name"]
    ]


def rank(query: str, tracks: list[Track]) -> list[Track]:
    key = normalize(query)
    words = set(key.split())
    if not words:
        return []
    hits = []
    for track in tracks:
        title = normalize(track.title)
        full = title + " " + normalize(track.artist)
        if not words.issubset(full.split()) and (" " + key) not in (" " + title):
            continue
        score = (title == key, title.startswith(key), key in title,
                 len(words.intersection(title.split())), -len(title))
        hits.append((score, track))
    hits.sort(key=lambda pair: pair[0], reverse=True)
    return [track for _, track in hits[:5]]


class Search:
    def __init__(self, http: aiohttp.ClientSession):
        self.http = http
        self.cache = {}
        self.lock = asyncio.Lock()
        self.retry_at = 0.0

    async def _catalogue(self, url, parse):
        if url not in self.cache:
            async with self.http.get(url) as response:
                response.raise_for_status()
                self.cache[url] = parse(await response.json())
        return self.cache[url]

    async def _openverse(self, query: str) -> list[Track]:
        # Restrict this additional index to the CC0 Open Well-Tempered Clavier
        # project. An arbitrary search hit's license label alone is insufficient.
        if time.monotonic() < self.retry_at:
            return []
        params = {"q": query, "license": "cc0", "source": "wikimedia_audio",
                  "length": "medium,long", "page_size": 20}
        async with self.http.get("https://api.openverse.org/v1/audio/", params=params) as r:
            if r.status == 429:
                self.retry_at = time.monotonic() + int(r.headers.get("Retry-After", "3600"))
                return []
            r.raise_for_status()
            data = await r.json()
        tracks = []
        for hit in data["results"]:
            url = hit.get("url") or ""
            page = hit.get("foreign_landing_url") or ""
            if (hit.get("license") == "cc0" and hit.get("source") == "wikimedia_audio"
                    and re.fullmatch(r"https://commons\.wikimedia\.org/w/index\.php\?curid=\d+", page)
                    and re.fullmatch(r"https://upload\.wikimedia\.org/wikipedia/commons/"
                                     r"[a-f0-9]/[a-f0-9]{2}/Kimiko_Ishizaka_-_Bach_-_"
                                     r"Well-Tempered_Clavier%2C_Book_1_-_[\w%.-]+\.ogg", url)):
                tracks.append(Track(hit["title"], "Bach · Kimiko Ishizaka", url, page))
        return tracks

    async def catalogue(self) -> list[Track]:
        async with self.lock:
            results = await asyncio.gather(
                self._catalogue(FREEPD, freepd), self._catalogue(GOLDBERG, goldberg),
                return_exceptions=True,
            )
        tracks = []
        for result in results:
            if isinstance(result, Exception):
                log.warning("Nguồn nhạc chưa sẵn sàng: %s", result)
            else:
                tracks.extend(result)
        return tracks

    async def suggest(self, query: str) -> list[Track]:
        if not self.cache:
            try:
                await asyncio.wait_for(self.catalogue(), timeout=1.8)
            except TimeoutError:
                pass
        tracks = [t for group in self.cache.values() for t in group if len(t.title) <= 100]
        if not normalize(query):
            return tracks[:5]
        return rank(query, tracks)

    async def find(self, query: str) -> list[Track]:
        if not normalize(query):
            raise MusicError("Hãy nhập tên bài hát.")
        tracks = await self.catalogue()
        if set(normalize(query).split()) & {"bach", "kimiko", "ishizaka", "bwv",
                                            "prelude", "fugue", "clavier"}:
            try:
                tracks.extend(await self._openverse(query))
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError):
                log.warning("Openverse chưa sẵn sàng.", exc_info=True)
        if not tracks:
            raise MusicError("Chưa kết nối được với nguồn nhạc. Hãy thử lại sau.")
        hits = rank(query, tracks)
        if not hits:
            raise MusicError("Không tìm thấy bản CC0 phù hợp trong các nguồn hiện có. "
                             "Thử tên khác, chẳng hạn **Attic Secrets**.")
        return hits
