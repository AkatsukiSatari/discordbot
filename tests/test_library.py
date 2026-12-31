import asyncio
import io
import os
import sqlite3
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image

from cogs.music import Music, reference_card
from cogs.music_panel import artwork, music_card
from music.library import Library, MAX_UPLOAD
from music.player import Stream
from music.search import MusicError, NoRecording, Reference, Search, Track, well_tempered


def attachment(name="test.wav", data=None):
    if data is None:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setparams((1, 2, 8000, 0, "NONE", "PCM"))
            out.writeframes(bytes(32000))
        data = buf.getvalue()
    return SimpleNamespace(filename=name, size=len(data), read=AsyncMock(return_value=data))


def response(data):
    ctx = MagicMock()
    ctx.__aenter__.return_value = SimpleNamespace(json=AsyncMock(return_value=data),
                                                 status=200, raise_for_status=MagicMock())
    return ctx


class LibraryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "server audio"
        self.dbfile = Path(folder.name) / "store.db"
        self.lib = self.open_library()
        self.search = Search(None, self.lib)
        self.search.catalogue = AsyncMock(return_value=[])

    def open_library(self):
        db = sqlite3.connect(self.dbfile)
        self.addCleanup(db.close)
        return Library(db, self.root)

    async def test_upload_restart_local_playback_and_guild_isolation(self):
        song = await self.lib.upload(12, attachment("../../escape.wav"),
                                     "Bình minh", "Nhóm Gió", "Thử")
        self.assertEqual(song.local_path.parent, self.root / "12")
        self.assertEqual(song.duration, "0:02")
        self.lib.db.close()
        self.search.library = self.open_library()
        self.assertEqual(await self.search.find("binh minh nhom gio", guild=12), [song])
        self.assertEqual(await self.search.suggest("binh", guild=12), [song])
        self.assertEqual(await self.search.suggest("binh", guild=13, provider="library"), [])
        with self.assertRaises(MusicError):
            await self.search.find(song.title, guild=13, provider="library")
        self.search.catalogue.assert_not_awaited()
        player = SimpleNamespace(current=song, voice=SimpleNamespace(is_paused=lambda: False),
                                 queue=[], looping=False)
        card = music_card(player)
        self.assertIn("Thư viện server", card.footer.text)
        self.assertNotIn(str(self.root), str(card.to_dict()))
        self.assertIsNone(card.url)

        def decode():
            stream = Stream(song)
            try:
                while stream.read():
                    pass
                return stream.frames
            finally:
                stream.cleanup()
        self.assertGreater(await asyncio.wait_for(asyncio.to_thread(decode), 15), 80)

    async def test_invalid_corrupt_and_oversized_uploads(self):
        oversized = attachment()
        oversized.size = MAX_UPLOAD + 1
        for invalid in [attachment("x.exe"), attachment("x.mp3", b"not audio"), oversized]:
            with self.assertRaises(MusicError):
                await self.lib.upload(1, invalid)
        oversized.read.assert_not_awaited()
        self.assertFalse(self.lib.tracks(1))
        self.assertFalse(self.root.exists())

    async def test_custom_artwork_survives_restart_and_is_counted(self):
        img = io.BytesIO()
        Image.new("RGB", (1200, 1200), "gold").save(img, "PNG")
        await self.lib.upload(12, attachment(), artwork=attachment("test.png", img.getvalue()))
        song, = self.open_library().tracks(12)
        url, files = artwork(song, True, None)
        self.assertEqual(url, "attachment://cover.jpg")
        self.addCleanup(files[0].close)
        with Image.open(io.BytesIO(files[0].fp.read())) as photo:
            self.assertEqual(photo.size, (960, 960))
        size, = self.lib.db.execute("SELECT size FROM music_uploads WHERE guild=12").fetchone()
        self.assertEqual(size, song.local_path.stat().st_size + song.local_path.with_suffix(".jpg").stat().st_size)

    async def test_invalid_cover_does_not_write_audio(self):
        with self.assertRaisesRegex(MusicError, "Ảnh bìa"):
            await self.lib.upload(1, attachment(), artwork=attachment("bad.jpg", b"not an image"))
        self.assertFalse(self.root.exists())

    async def test_upload_command_duplicate_missing_file_and_restore(self):
        i = MagicMock(guild_id=1)
        i.response.defer = AsyncMock()
        i.edit_original_response = AsyncMock()
        cog = Music(MagicMock(), self.search)
        await cog.upload.callback(cog, i, attachment("Tên bài.wav"))
        i.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
        song, = self.lib.tracks(1)
        self.assertEqual(song.title, "Tên bài")
        with self.assertRaisesRegex(MusicError, "đã có"):
            await self.lib.upload(1, attachment("another.wav"))
        song.local_path.unlink()
        self.assertEqual(self.lib.tracks(1), [])
        restored = await self.lib.upload(1, attachment("Tên bài.wav"))
        self.assertEqual(restored, song)

    async def test_library_quota_rollback(self):
        with patch("music.library.MAX_BYTES", 1):
            with self.assertRaisesRegex(MusicError, "GiB"):
                await self.lib.upload(1, attachment())
        self.lib.db.execute("""CREATE TRIGGER block BEFORE INSERT ON music_uploads
                               BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            await self.lib.upload(1, attachment())
        self.assertEqual(list(self.root.rglob("*.ogg")), [])

    async def test_linked_upload_survives_restart_without_api(self):
        link = "https://youtu.be/abcdefghijk?t=32"
        track = await self.lib.upload(5, attachment(), "Bản riêng", link=link)
        self.assertEqual(track.source_link, "https://www.youtube.com/watch?v=abcdefghijk")
        self.search.library = self.open_library()
        self.search.metadata = AsyncMock(side_effect=MusicError("no API"))
        self.assertEqual(await self.search.find(track.source_link, guild=5), [track])
        self.search.metadata.assert_not_awaited()
        with self.assertRaisesRegex(MusicError, "no API"):
            await self.search.find(link, guild=6)
        data = attachment()
        with self.assertRaises(MusicError):
            await self.lib.upload(6, data, link="https://example.org/x.mp3")
        data.read.assert_not_awaited()

    async def test_online_only_and_local_priority(self):
        local = await self.lib.upload(5, attachment(), "Bản riêng")
        remote = Track(local.title, "CC0", "https://example.org/a", "")
        self.search.catalogue.return_value = [remote]
        self.search.cache["test"] = [remote]
        self.search.references = AsyncMock()
        self.assertEqual(await self.search.find(local.title, 5), [local])
        self.assertEqual(await self.search.find(local.title, 5, "online"), [remote])
        self.assertEqual(await self.search.suggest(local.title, 5, "online"), [remote])
        with self.assertRaisesRegex(MusicError, "CC0"):
            await self.search.find("totally unrelated", 5, "online")
        self.search.references.assert_not_awaited()

    async def test_recording_menu_upload_and_permissions(self):
        i = MagicMock(guild_id=17)
        i.user.id = 50
        i.client.store.rule.return_value = None
        i.permissions.manage_guild = True
        i.response.defer = AsyncMock()
        i.response.send_modal = AsyncMock()
        i.response.send_message = AsyncMock()
        i.edit_original_response = AsyncMock()
        cog = Music(MagicMock(), self.search)
        first = Reference("https://www.youtube.com/watch?v=abcdefghijk", "10 hour", duration="10:01:31")
        ref = Reference("https://www.youtube.com/watch?v=bcdefghijkl", "1 hour", duration="1:00:01")
        cog.session(i).request = AsyncMock(side_effect=NoRecording(first, [ref]))
        await cog.request(i, "1 hour", False)
        menu = i.edit_original_response.call_args.kwargs["view"]
        self.assertEqual([o.description for o in menu.choose.options], ["10:01:31", "1:00:01"])
        menu.choose._values = ["1"]
        i.user.id = 15
        await menu.choose.callback(i)
        i.response.send_modal.assert_not_awaited()
        i.user.id = 50
        await menu.choose.callback(i)
        form = i.response.send_modal.call_args.args[0]
        self.assertEqual(form.ref, ref)
        self.assertEqual(form.to_dict()["components"][0]["component"]["type"], 19)
        form.audio._values = [attachment()]
        form.name._value = "Bản riêng"
        i.permissions.manage_guild = False
        await form.on_submit(i)
        self.assertFalse(self.lib.tracks(17))
        i.permissions.manage_guild = True
        await form.on_submit(i)
        track, = self.lib.tracks(17)
        self.assertEqual(track.source_link, ref.link)
        buttons = i.edit_original_response.call_args.kwargs["view"]
        cog.request = AsyncMock()
        await buttons.play.callback(i)
        cog.request.assert_awaited_once_with(i, track, False)
        i.client.store.rule.return_value = set()
        i.user.roles = []
        await buttons.queue.callback(i)
        self.assertEqual(cog.request.await_count, 1)
        i.client.store.rule.return_value = None
        await buttons.queue.callback(i)
        cog.request.assert_awaited_with(i, track, True)

    async def test_matching_uploaded_track_by_link(self):
        song = await self.lib.upload(1, attachment("Aria.wav"))
        link = "https://www.youtube.com/watch?v=abcdefghijk"
        self.search.metadata = AsyncMock(return_value=Reference(link, "Art - Aria (Official Audio)"))
        chosen, = await self.search.find(link, guild=1)
        self.assertEqual(chosen.local_path, song.local_path)
        self.assertEqual(chosen.reference.link, link)
        self.assertEqual(chosen.url, "")
        self.search.catalogue.assert_not_awaited()


class MetadataTests(unittest.IsolatedAsyncioTestCase):
    def test_wikimedia_only_allows_pinned_cc0_files(self):
        url = ("https://upload.wikimedia.org/wikipedia/commons/b/b6/Kimiko_Ishizaka_-_Bach_-_"
               "Well-Tempered_Clavier%2C_Book_1_-_01_Prelude.ogg")
        info = {"url": url + "?utm_source=test", "extmetadata": {"LicenseShortName": {"value": "CC0"}}}
        page = {"title": "File:Kimiko Ishizaka - Bach - Well-Tempered Clavier, Book 1 - 01 Prelude.ogg",
                "imageinfo": [info]}
        data = {"query": {"pages": {"39449821": page, "928": page}}}
        song, = well_tempered(data)
        self.assertEqual((song.title, song.url), ("Prelude", url))
        info["url"] = url.replace("upload.wikimedia.org", "example.org")
        with self.assertRaises(ValueError):
            well_tempered(data)
        info["url"] = url
        info["extmetadata"]["LicenseShortName"]["value"] = "CC BY"
        with self.assertRaises(ValueError):
            well_tempered(data)

    def setUp(self):
        self.http = MagicMock()
        self.search = Search(self.http)
        self.song = Track("Attic Secrets", "Test", "https://example.org/a", "https://example.org")
        self.search.catalogue = AsyncMock(return_value=[self.song])

    @patch.dict(os.environ, {"YOUTUBE_API_KEY": "", "SPOTIFY_CLIENT_ID": "", "SPOTIFY_CLIENT_SECRET": ""})
    async def test_clean_title_typo_missing_keys_and_no_false_positive(self):
        for q in ("Attic Secrets (Official Audio)", "Atic Secrets"):
            self.assertEqual(await self.search.find(q), [self.song])
        with self.assertRaisesRegex(MusicError, "/upload"):
            await self.search.find("missing song and artist")
        for provider in ("youtube", "spotify"):
            with self.assertRaisesRegex(MusicError, "dán link"):
                await self.search.find("anything", provider=provider)
        self.http.get.assert_not_called()

    @patch.dict(os.environ, {"SPOTIFY_CLIENT_ID": "test", "SPOTIFY_CLIENT_SECRET": "dummy"})
    async def test_spotify_search_track_details_and_reuse_token(self):
        track = {"name": self.song.title, "id": "A"*22, "artists": [{"name": "Test"}],
                 "album": {"name": "Album", "images": [{"url": "https://i.scdn.co/image/1"}]},
                 "duration_ms": 222000}
        self.http.post.return_value = response({"access_token": "example", "expires_in": 3600})
        self.http.get.side_effect = [response({"tracks": {"items": [track]}}), response(track)]
        chosen, = await self.search.find("anything", provider="spotify")
        self.assertEqual(chosen.url, self.song.url)
        self.assertEqual(chosen.reference.duration, "3:42")
        self.assertEqual(chosen.reference.album, "Album")
        self.assertEqual(await self.search.metadata(chosen.reference.link), chosen.reference)
        self.http.post.assert_called_once()
        self.assertEqual(self.http.get.call_args_list[0].kwargs["params"]["q"], "anything")

    @patch.dict(os.environ, {"YOUTUBE_API_KEY": "test"})
    async def test_youtube_details_no_playable_match(self):
        snippet = {"title": "Unmatched", "channelTitle": "Test"}
        ids = [str(i)*11 for i in range(5)]
        self.http.get.side_effect = [
            response({"items": [{"id": {"videoId": v}, "snippet": snippet} for v in ids]}),
            response({"items": [{"id": v, "snippet": snippet, "contentDetails": {"duration": "PT2M3S"}}
                                for v in ids]}),
        ]
        with self.assertRaises(NoRecording) as error:
            await self.search.find("song", provider="youtube")
        exc = error.exception
        self.assertEqual(exc.reference.duration, "2:03")
        self.assertEqual(len(exc.alternatives), 4)
        self.assertIn(ids[-1], str(reference_card(exc.reference, exc.alternatives).to_dict()))

    async def test_provider_failure_does_not_hide_other_results(self):
        ref = Reference("https://open.spotify.com/track/" + "x"*22, self.song.title)
        self.search.youtube_titles = AsyncMock(side_effect=MusicError("busy"))
        self.search.spotify_titles = AsyncMock(return_value=[ref])
        result, = await self.search.find("different")
        self.assertEqual(result.reference, ref)
