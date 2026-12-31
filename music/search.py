"""Search online catalogues. Only trusted sources construct playback URLs."""
import asyncio
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from html import unescape
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote, parse_qs, urlsplit

import aiohttp

log = logging.getLogger(__name__)
USER_AGENT = "Wingsbeat/1.0 (https://github.com/AkatsukiSatari/discordbot)"
REV = "cf011c7016595833b550a88ff127f089188b25f8"
FREEPD = f"https://api.github.com/repos/0lhi/FreePD/git/trees/{REV}?recursive=1"
GOLDBERG = "https://archive.org/metadata/OpenGoldbergVariations"
# Wikimedia Commons, Open Well-Tempered Clavier, Book 1. Only these Ogg pages.
WTC_IDS = (
    39449821, 39464160, 39464911, 39464910, 39464909, 39464912, 39464913, 39464914,
    39464916, 39464917, 39464918, 39464919, 39464921, 39464920, 39464924, 39464922,
    39464923, 39464925, 39464929, 39464926, 39464928, 39464930, 39464932, 39464933,
    39464934, 39464935, 39464936, 39464938, 39464937, 39464939, 39464941, 39464940,
    39464942, 39464946, 39464944, 39464945, 39464947, 39464949, 39464948, 39464951,
    39464950, 39464952, 39464954, 39464956, 39464955, 39464957, 39464958, 39464959,
)
WTC = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&prop=imageinfo"
       "&iiprop=url%7Cextmetadata&iiextmetadatafilter=LicenseShortName&pageids="
       + "%7C".join(map(str, WTC_IDS)))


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
    def __init__(self, ref, alternatives=()):
        self.reference = ref
        self.alternatives = alternatives
        super().__init__("Đã tìm thấy thông tin, nhưng chưa có bản phát phù hợp. "
                         "Dùng `/upload` để thêm tệp bạn được phép chia sẻ trong server.")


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
    local_path: Path | None = None
    requester: int | None = field(default=None, compare=False)
    source_link: str = ""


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


def clean_title(title):
    return re.sub(r"\s*[\[(](?:official|lyrics?|audio|music video|visualizer)[^\])]*[\])]", "", title,
                  flags=re.I).strip()


def match_reference(ref, tracks):
    linked = [replace(t, reference=ref) for t in tracks if t.source_link and t.source_link == ref.link]
    if linked:
        return linked[:5]
    clean = clean_title(ref.title)
    keys = [normalize(clean)] + [normalize(p) for p in re.split(r"\s+[-–—|]\s+", clean)]
    hits = []
    for key in dict.fromkeys(keys):
        if not key:
            continue
        for track in tracks:
            if normalize(clean_title(track.title)) == key and track not in hits:
                hits.append(track)
    if ref.author:
        hits.sort(key=lambda t: normalize(t.artist) != normalize(ref.author))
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


def well_tempered(data):
    pages = data["query"]["pages"]
    tracks = []
    prefix = "File:Kimiko Ishizaka - Bach - Well-Tempered Clavier, Book 1 - "
    for page_id in WTC_IDS:
        page = pages.get(str(page_id), {})
        title = page.get("title", "")
        if not title.startswith(prefix) or not title.endswith(".ogg"):
            continue
        for info in page.get("imageinfo", []):
            license_name = info.get("extmetadata", {}).get("LicenseShortName", {}).get("value")
            url = info.get("url", "").partition("?")[0]
            if license_name != "CC0" or not re.fullmatch(
                    r"https://upload\.wikimedia\.org/wikipedia/commons/[a-f0-9]/[a-f0-9]{2}/"
                    r"Kimiko_Ishizaka_-_Bach_-_Well-Tempered_Clavier%2C_Book_1_-_[\w%.-]+\.ogg", url):
                continue
            name = re.sub(r"^\d+ ", "", title[len(prefix):-4])
            tracks.append(Track(name, "Bach · Kimiko Ishizaka", url,
                                f"https://commons.wikimedia.org/?curid={page_id}",
                                "Open Well-Tempered Clavier, Book 1"))
    if not tracks:
        raise ValueError("Không xác nhận được các bản thu CC0 trên Wikimedia")
    return tracks


def rank(query: str, tracks: list[Track]) -> list[Track]:
    key = normalize(query)
    words = set(key.split())
    if not words:
        return []
    hits = []
    for track in tracks:
        title = normalize(track.title)
        full = title + " " + normalize(track.artist) + " " + normalize(track.album)
        if not words.issubset(full.split()) and (" " + key) not in (" " + title):
            continue
        score = (title == key, title.startswith(key), key in title,
                 len(words.intersection(title.split())), -len(title))
        hits.append((score, track))
    hits.sort(key=lambda pair: pair[0], reverse=True)
    return [track for _, track in hits[:5]]


def similar(query, tracks):
    key = normalize(query)
    if not 5 <= len(key) <= 120:
        return []
    titles = {normalize(t.title): t for t in reversed(tracks)}
    names = get_close_matches(key, titles, n=5, cutoff=0.84)
    return [titles[name] for name in names]


class Search:
    def __init__(self, http: aiohttp.ClientSession, library=None):
        self.http = http
        self.library = library
        self.cache = {}
        self.lock = asyncio.Lock()
        self.retry_at = 0.0
        self.spotify_token = None
        self.spotify_expiry = 0

    async def spotify_api(self, path, params=None):
        client, secret = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if not client or not secret:
            raise MusicError("Chưa cấu hình tìm theo tên trên Spotify. Hãy dán link bài hát.")
        if time.monotonic() >= self.spotify_expiry:
            async with self.http.post("https://accounts.spotify.com/api/token",
                                      headers={"Authorization": aiohttp.encode_basic_auth(client, secret)},
                                      data={"grant_type": "client_credentials"},
                                      allow_redirects=False) as response:
                response.raise_for_status()
                data = await response.json()
                self.spotify_token = data["access_token"]
                self.spotify_expiry = time.monotonic() + int(data["expires_in"]) - 60
        async with self.http.get("https://api.spotify.com/v1/" + path, params=params,
                                 headers={"Authorization": "Bearer " + self.spotify_token},
                                 allow_redirects=False) as response:
            if response.status == 401:
                self.spotify_expiry = 0
            response.raise_for_status()
            return await response.json()

    @staticmethod
    def spotify_ref(link, data):
        minutes, seconds = divmod(data["duration_ms"] // 1000, 60)
        album = data["album"]
        images = album.get("images") or []
        return Reference(link, data["name"], ", ".join(a["name"] for a in data["artists"]),
                         album["name"], f"{minutes}:{seconds:02d}", images[0]["url"] if images else "")

    async def spotify_titles(self, query):
        if not (os.getenv("SPOTIFY_CLIENT_ID") and os.getenv("SPOTIFY_CLIENT_SECRET")):
            return []
        try:
            data = await self.spotify_api("search", {"q": query, "type": "track", "limit": 5, "market": "VN"})
            return [self.spotify_ref("https://open.spotify.com/track/" + t["id"], t)
                    for t in data["tracks"]["items"] if t and re.fullmatch(r"[a-zA-Z0-9]{22}", t["id"])]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            raise MusicError("Spotify chưa phản hồi. Hãy thử lại hoặc dán link bài hát.") from None

    async def metadata(self, link):
        spotify = link.startswith("https://open.spotify.com/")
        if not spotify and os.getenv("YOUTUBE_API_KEY"):
            details = await self.youtube_details([link[-11:]])
            if details:
                return details[0]
        client, secret = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if spotify and client and secret:
            try:
                data = await self.spotify_api("tracks/" + link.rsplit("/", 1)[1])
                return self.spotify_ref(link, data)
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

    async def youtube_details(self, ids):
        if not ids:
            return []
        try:
            async with self.http.get("https://www.googleapis.com/youtube/v3/videos",
                                     params={"part": "snippet,contentDetails", "id": ",".join(ids)},
                                     headers={"X-Goog-Api-Key": os.environ["YOUTUBE_API_KEY"]},
                                     allow_redirects=False) as response:
                response.raise_for_status()
                items = (await response.json())["items"]
            refs = {}
            for item in items:
                video, snippet = item["id"], item["snippet"]
                duration = ""
                match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", item["contentDetails"]["duration"])
                if match:
                    h, m, s = (int(n or 0) for n in match.groups())
                    duration = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
                refs[video] = Reference("https://www.youtube.com/watch?v=" + video, snippet["title"],
                                        snippet["channelTitle"], duration=duration,
                                        cover=f"https://i.ytimg.com/vi/{video}/hqdefault.jpg")
            return [refs[video] for video in ids if video in refs]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            return []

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
            refs = [Reference("https://www.youtube.com/watch?v=" + item["id"]["videoId"],
                              unescape(item["snippet"]["title"]), item["snippet"]["channelTitle"],
                              cover="https://i.ytimg.com/vi/" + item["id"]["videoId"] + "/hqdefault.jpg")
                    for item in data["items"] if re.fullmatch(r"[\w-]{11}", item["id"]["videoId"], re.ASCII)]
            return await self.youtube_details([ref.link[-11:] for ref in refs]) or refs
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
                self._catalogue(WTC, well_tempered),
                return_exceptions=True,
            )
        tracks = []
        for result in results:
            if isinstance(result, Exception):
                log.warning("Nguồn nhạc chưa sẵn sàng: %s", result)
            else:
                tracks.extend(result)
        return tracks

    def local(self, guild):
        return self.library.tracks(guild) if self.library and guild else []

    async def suggest(self, query: str, guild=None, provider="auto") -> list[Track]:
        if "://" in query:
            return []
        if provider in ("youtube", "spotify"):
            return []  # Avoid remote searches on every keystroke.
        local = [] if provider == "online" else self.local(guild)
        hits = rank(query, local) if normalize(query) else local[:5]
        if provider == "library" or hits:
            return hits
        if not self.cache:
            try:
                await asyncio.wait_for(self.catalogue(), timeout=1.8)
            except TimeoutError:
                pass
        tracks = [t for group in self.cache.values() for t in group if len(t.title) <= 100]
        if not normalize(query):
            return tracks[:5]
        return rank(query, tracks)

    async def references(self, query, provider):
        if provider == "youtube" and not os.getenv("YOUTUBE_API_KEY"):
            raise MusicError("Chưa cấu hình tìm theo tên trên YouTube. Hãy dán link video vào /play hoặc /queue.")
        if provider == "spotify" and not (os.getenv("SPOTIFY_CLIENT_ID") and os.getenv("SPOTIFY_CLIENT_SECRET")):
            raise MusicError("Chưa cấu hình tìm theo tên trên Spotify. Hãy dán link bài hát vào /play hoặc /queue.")
        sources = {"youtube": self.youtube_titles, "spotify": self.spotify_titles}
        results = await asyncio.gather(*(lookup(query) for name, lookup in sources.items()
                                         if provider in ("auto", name)), return_exceptions=True)
        errors = [r for r in results if isinstance(r, Exception)]
        groups = [r for r in results if isinstance(r, list)]
        refs = list(dict.fromkeys(ref for row in zip_longest(*groups) for ref in row if ref is not None))
        if not refs and errors:
            raise errors[0]
        return refs

    async def find(self, query: str, guild=None, provider="auto") -> list[Track]:
        if not normalize(query):
            raise MusicError("Hãy nhập tên bài hát.")
        link = media_link(query)
        local = [] if provider == "online" else self.local(guild)
        if link:
            linked = [t for t in local if t.source_link == link]
            if linked:
                return linked[:5]
            ref = await self.metadata(link)
            query = ref.title
            hits = match_reference(ref, local)
            if hits:
                return hits
        else:
            query = clean_title(query) or query
            if provider in ("auto", "library"):
                hits = rank(query, local)
                if hits:
                    return hits
        if provider == "library":
            if not link and (hits := similar(query, local)):
                return hits
            raise MusicError("Thư viện server chưa có bản này. Dùng `/upload` để thêm tệp bạn có quyền phát.")

        remote = provider in ("youtube", "spotify") and not link
        refs = await self.references(query, provider) if remote else []
        if remote and not refs:
            raise MusicError("Dịch vụ tra cứu không tìm thấy bài nào. Thử tên khác hoặc dán link.")
        tracks = local + await self.catalogue()
        if WTC not in self.cache and set(normalize(query).split()) & {
                "bach", "kimiko", "ishizaka", "bwv", "prelude", "fugue", "clavier"}:
            try:
                tracks.extend(await self._openverse(query))
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError):
                log.warning("Openverse chưa sẵn sàng.", exc_info=True)
        if link:
            matches = match_reference(ref, tracks)
            if not matches and provider == "online":
                raise MusicError("Không có bản CC0 khớp liên kết này. Hãy thử nguồn Tự động.")
            if not matches:
                raise NoRecording(ref)
            return matches
        if not remote:
            hits = rank(query, tracks) or similar(query, tracks)
            if hits:
                return hits
            if provider == "online":
                if not tracks:
                    raise MusicError("Chưa kết nối được kho CC0. Thử lại sau.")
                raise MusicError("Kho CC0 chưa có bài này. Hãy thử nguồn Tự động hoặc /upload.")
            refs = await self.references(query, provider)
        hits = {}
        for ref in refs:
            for track in match_reference(ref, tracks):
                hits.setdefault(track.local_path or track.url, track)
                if len(hits) == 5:
                    return list(hits.values())
        if hits:
            return list(hits.values())
        if refs:
            raise NoRecording(refs[0], refs[1:5])
        if not tracks:
            raise MusicError("Chưa kết nối được với nguồn nhạc. Hãy thử lại sau.")
        raise MusicError("Chưa có bản phù hợp trong thư viện server và danh mục CC0. "
                         "Dán link YouTube hoặc Spotify để tra cứu thông tin, hoặc dùng `/upload` "
                         "để thêm bản thu bạn có quyền phát.")
