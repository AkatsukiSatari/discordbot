"""Search online catalogues. Only trusted sources construct playback URLs."""
import asyncio
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, replace
from html import unescape
from urllib.parse import quote, parse_qs, urlsplit

import aiohttp

log = logging.getLogger(__name__)
REV = "cf011c7016595833b550a88ff127f089188b25f8"
FREEPD = f"https://api.github.com/repos/0lhi/FreePD/git/trees/{REV}?recursive=1"
GOLDBERG = "https://archive.org/metadata/OpenGoldbergVariations"


class MusicError(Exception):
    """Thông báo có thể hiển thị trực tiếp cho người dùng."""


@dataclass(frozen=True)
class Reference:
    link: str
    title: str
    author: str = ""
    album: str = ""
    duration: str = ""
    cover: str = ""


class NoRecording(MusicError):
    def __init__(self, ref):
        self.reference = ref
        super().__init__("Đã tra cứu được bài hát nhưng chưa có bản CC0 khớp tên để phát.")


@dataclass(frozen=True)
class Track:
    title: str
    artist: str
    url: str
    page: str
    album: str = ""
    duration: str = ""
    cover: str = ""
    reference: Reference | None = None


def media_link(query):
    """Canonicalize identifiers. Never request a user-supplied URL."""
    query = query.strip().strip("<>")
    if "://" not in query and not query.startswith(("www.", "youtube.com/", "youtu.be/", "open.spotify.com/", "music.youtube.com/")):
        return None
    try:
        url = urlsplit(query if "://" in query else "https://" + query)
        host = url.hostname
    except ValueError:
        raise MusicError("Liên kết không hợp lệ.") from None
    if url.scheme in ("http", "https"):
        if host == "open.spotify.com":
            match = re.fullmatch(r"/(?:intl-[\w-]+/)?track/([a-zA-Z0-9]{22})/?", url.path)
            if match:
                return "https://open.spotify.com/track/" + match[1]
        if host in ("youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com", "youtu.be"):
            video = ""
            if host == "youtu.be":
                video = url.path.strip("/")
            elif url.path == "/watch":
                video = parse_qs(url.query).get("v", [""])[0]
            elif url.path.startswith(("/shorts/", "/embed/", "/live/")):
                video = url.path.split("/")[2]
            if re.fullmatch(r"[\w-]{11}", video, re.ASCII):
                return "https://www.youtube.com/watch?v=" + video
    raise MusicError("Hãy gửi link một video YouTube hoặc một bài Spotify, không gửi playlist.")


def match_reference(ref, tracks):
    # Prefer exact titles, removing common video labels and artist prefixes.
    clean = re.sub(r"\s*[\[(](?:official|lyrics?|audio|music video|visualizer)[^\])]*[\])]", "", ref.title, flags=re.I)
    keys = [normalize(clean)] + [normalize(p) for p in re.split(r"\s+[-–—|]\s+", clean)]
    hits = []
    for key in dict.fromkeys(keys):
        if not key:
            continue
        for track in tracks:
            if normalize(track.title) == key and track not in hits:
                hits.append(track)
    return [replace(t, reference=ref) for t in hits[:5]]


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
              "https://archive.org/details/OpenGoldbergVariations",
              f.get("album") or "Open Goldberg Variations", f.get("length") or "",
              "https://archive.org/services/img/OpenGoldbergVariations")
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
        self.spotify_token = None
        self.spotify_expiry = 0

    async def spotify_track(self, link, client, secret):
        if time.monotonic() >= self.spotify_expiry:
            async with self.http.post("https://accounts.spotify.com/api/token",
                                      auth=aiohttp.BasicAuth(client, secret),
                                      data={"grant_type": "client_credentials"},
                                      allow_redirects=False) as response:
                response.raise_for_status()
                data = await response.json()
                self.spotify_token = data["access_token"]
                self.spotify_expiry = time.monotonic() + int(data["expires_in"]) - 60
        async with self.http.get("https://api.spotify.com/v1/tracks/" + link.rsplit("/", 1)[1],
                                 headers={"Authorization": "Bearer " + self.spotify_token},
                                 allow_redirects=False) as response:
            response.raise_for_status()
            data = await response.json()
        minutes, seconds = divmod(data["duration_ms"] // 1000, 60)
        album = data["album"]
        images = album.get("images") or []
        return Reference(link, data["name"], ", ".join(a["name"] for a in data["artists"]),
                         album["name"], f"{minutes}:{seconds:02d}", images[0]["url"] if images else "")

    async def metadata(self, link):
        spotify = link.startswith("https://open.spotify.com/")
        client, secret = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if spotify and client and secret:
            try:
                return await self.spotify_track(link, client, secret)
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
                log.warning("Spotify Web API chưa sẵn sàng, thử oEmbed.")
        endpoint = "https://open.spotify.com/oembed" if spotify else "https://www.youtube.com/oembed"
        try:
            async with self.http.get(endpoint, params={"url": link, "format": "json"},
                                     allow_redirects=False) as response:
                response.raise_for_status()
                data = await response.json()
            title = data["title"].strip()
            cover = data.get("thumbnail_url") or ""
            if not re.fullmatch(r"https://(?:i\.ytimg\.com|i\.scdn\.co|image-cdn-[\w-]+\.spotifycdn\.com)/[\w./%-]+", cover):
                cover = ""
            return Reference(link, title, data.get("author_name") or "", cover=cover)
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            raise MusicError("Không đọc được thông tin bài. Hãy kiểm tra link công khai hoặc nhập tên bài.") from None

    async def youtube_titles(self, query):
        key = os.getenv("YOUTUBE_API_KEY")
        if not key:
            return []
        params = {"part": "snippet", "type": "video", "videoCategoryId": "10",
                  "q": query, "maxResults": 5}
        try:
            async with self.http.get("https://www.googleapis.com/youtube/v3/search",
                                     params=params, headers={"X-Goog-Api-Key": key},
                                     allow_redirects=False) as response:
                response.raise_for_status()
                data = await response.json()
            return [Reference("https://www.youtube.com/watch?v=" + item["id"]["videoId"],
                              unescape(item["snippet"]["title"]), item["snippet"]["channelTitle"],
                              cover="https://i.ytimg.com/vi/" + item["id"]["videoId"] + "/hqdefault.jpg")
                    for item in data["items"] if re.fullmatch(r"[\w-]{11}", item["id"]["videoId"], re.ASCII)]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            raise MusicError("Không tra cứu được YouTube. Thử dán link video hoặc kiểm tra hạn mức API.") from None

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
        if "://" in query:
            return []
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
        link = media_link(query)
        if link:
            ref = await self.metadata(link)
            query = ref.title
        tracks = await self.catalogue()
        if set(normalize(query).split()) & {"bach", "kimiko", "ishizaka", "bwv",
                                            "prelude", "fugue", "clavier"}:
            try:
                tracks.extend(await self._openverse(query))
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError):
                log.warning("Openverse chưa sẵn sàng.", exc_info=True)
        if not tracks:
            raise MusicError("Chưa kết nối được với nguồn nhạc. Hãy thử lại sau.")
        if link:
            matches = match_reference(ref, tracks)
            if not matches:
                raise NoRecording(ref)
            return matches
        hits = rank(query, tracks)
        if not hits:
            seen = set()
            for ref in await self.youtube_titles(query):
                for track in match_reference(ref, tracks):
                    if track.url not in seen:
                        hits.append(track)
                        seen.add(track.url)
            hits = hits[:5]
        if not hits:
            raise MusicError("Không tìm thấy bản CC0 phù hợp trong các nguồn hiện có. "
                             "Thử tên khác, chẳng hạn **Attic Secrets**.")
        return hits
