import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.music import Music, Session, reference_card
from cogs.music_panel import Controls, music_card
from cogs.welcome import Welcome
from main import MusicBot
from music.player import Player
from music.search import (MusicError, Reference, Search, Track, freepd, goldberg,
                          media_link, normalize, rank)


def song(name):
    return Track(name, "test", "https://example.org/audio", "https://example.org")


A, B, C = map(song, "ABC")


class Voice:
    def __init__(self):
        self.started = []
        self.after = None
        self.connected = True
        self.paused = False

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def is_paused(self):
        return self.paused

    def is_connected(self):
        return self.connected

    def play(self, source, *, after):
        assert self.after is None
        self.paused = False
        self.started.append(source)
        self.after = after

    def stop(self):
        if self.after:
            callback, self.after = self.after, None
            callback(None)

    async def disconnect(self, force):
        self.connected = False
        self.stop()

    async def end(self, error=None):
        callback, self.after = self.after, None
        await asyncio.to_thread(callback, error)
        await asyncio.sleep(0)


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.messages = []
        self.player = Player(self.messages.append, source=lambda t: t)
        self.voice = self.player.voice = Voice()

    async def test_fifo(self):
        p = self.player
        self.assertEqual(p.submit(A, True), 0)
        self.assertEqual(p.submit(B, True), 1)
        self.assertEqual(p.submit(C, True), 2)
        for _ in range(3):
            await self.voice.end()
        self.assertEqual(self.voice.started, [A, B, C])
        self.assertIsNone(p.current)
        self.assertEqual(len(self.messages), 2)

    async def test_loop_preserves_queue(self):
        p = self.player
        p.submit(A, False)
        p.submit(B, True)
        self.assertTrue(p.toggle())
        await self.voice.end()
        self.assertEqual(list(p.queue), [B])
        self.assertFalse(p.toggle())
        await self.voice.end()
        self.assertEqual(self.voice.started, [A, A, B])

    async def test_replacement_and_stop_ignore_late_callbacks(self):
        p = self.player
        p.submit(A, False)
        p.submit(B, True)
        p.toggle()
        p.submit(C, False)
        await asyncio.sleep(0)
        self.assertFalse(p.looping)
        self.assertEqual(p.current, C)
        self.assertEqual(list(p.queue), [B])
        p.toggle()
        p.reset()
        await asyncio.sleep(0)
        self.assertEqual(self.voice.started, [A, C])
        self.assertFalse(p.queue or p.looping or p.current)
        with self.assertRaises(MusicError):
            p.toggle()

    async def test_retry_then_skip_broken_stream(self):
        p = self.player
        p.submit(A, False)
        p.toggle()
        p.submit(B, True)
        with self.assertLogs("music.player", level="WARNING"):
            await self.voice.end(RuntimeError("broken"))
            await self.voice.end(RuntimeError("broken"))
        self.assertEqual(self.voice.started, [A, A, B])
        self.assertFalse(p.looping)

    async def test_skip_paused_loop_and_late_callback(self):
        p = self.player
        for t in (A, B, C):
            p.submit(t, True)
        p.toggle()
        self.voice.pause()
        p.skip()
        await asyncio.sleep(0)
        self.assertEqual(p.current, B)
        self.assertFalse(p.looping or self.voice.is_paused())
        self.assertEqual(list(p.queue), [C])
        p.skip()
        p.skip()
        await asyncio.sleep(0)
        self.assertIsNone(p.current)

    async def test_isolation_and_queue_length(self):
        other = Player(self.messages.append, source=lambda t: t)
        other.voice = Voice()
        other.submit(B, False)
        self.player.submit(A, False)
        for _ in range(100):
            self.player.submit(song("X" * 140), True)
        self.assertLessEqual(len(self.player.summary()), 2000)
        with self.assertRaises(MusicError):
            self.player.submit(C, True)
        self.player.reset()
        self.assertEqual(other.current, B)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.room = MagicMock(spec=discord.VoiceChannel)
        self.room.id = 123
        self.room.permissions_for.return_value = discord.Permissions.all()
        self.voice = Voice()
        self.voice.channel = self.room
        self.user = SimpleNamespace(id=1, voice=SimpleNamespace(channel=self.room))
        self.guild = SimpleNamespace(voice_client=self.voice, me=None)
        self.interaction = SimpleNamespace(user=self.user, guild=self.guild, guild_id=10,
                                           channel=None, edit_original_response=AsyncMock())
        self.session = Session()
        self.session.player.source = lambda t: t
        self.search = SimpleNamespace(find=AsyncMock(side_effect=lambda q, **kwargs: [song(q)]))

    async def request(self, q, enqueue=True):
        return await self.session.request(self.interaction, q, enqueue, self.search)

    def test_empty_timer_resets_on_room_change_or_unknown_member(self):
        room = SimpleNamespace(id=1, members=[SimpleNamespace(bot=True)], voice_states={1: None})
        self.assertFalse(self.session.room_expired(room, 0))
        other = SimpleNamespace(id=2, members=room.members, voice_states={1: None})
        self.assertFalse(self.session.room_expired(other, 300))
        other.voice_states[2] = None
        self.assertFalse(self.session.room_expired(other, 600))
        del other.voice_states[2]
        self.assertFalse(self.session.room_expired(other, 601))
        self.assertTrue(self.session.room_expired(other, 901))

    def setup_voice_events(self):
        bot = MagicMock()
        bot.user.id = 77
        bot.user.bot = True
        self.guild.id = 10
        bot.get_guild.return_value = self.guild
        music = Music(bot, self.search)
        music.sessions[10] = self.session
        self.user.guild = self.guild
        self.user.bot = False
        self.room.members = [bot.user, self.user]
        return music

    async def test_auto_leave_while_looping_only_after_last_person_leaves(self):
        music = self.setup_voice_events()
        await self.request("A", False)
        await self.request("B")
        self.session.player.toggle()
        other = SimpleNamespace(id=2, guild=self.guild, bot=False)
        here, gone = SimpleNamespace(channel=self.room), SimpleNamespace(channel=None)
        with patch("cogs.music.time") as clock:
            clock.monotonic.return_value = 0
            await music.on_voice_state_update(other, here, gone)
            clock.monotonic.return_value = 600
            await music.check_idle()
            self.assertTrue(self.voice.connected)
            self.room.members.remove(self.user)
            await music.on_voice_state_update(self.user, here, gone)
            clock.monotonic.return_value = 899
            await music.check_idle()
            self.assertTrue(self.session.player.looping)
            clock.monotonic.return_value = 900
            await music.check_idle()
            await asyncio.sleep(0)
            self.assertFalse(self.voice.connected)
            self.assertFalse(self.session.player.looping or self.session.player.queue)
            self.assertEqual(self.voice.started, [A])

    async def test_stop_stays_until_five_continuous_empty_minutes(self):
        music = self.setup_voice_events()
        self.interaction.response = SimpleNamespace(send_message=AsyncMock())
        await self.request("A", False)
        await self.request("B")
        p = self.session.player
        p.toggle()
        await music.stop.callback(music, self.interaction)
        await asyncio.sleep(0)
        self.assertIs(p.voice, self.voice)
        self.assertTrue(self.voice.connected)
        self.assertFalse(p.current or p.queue or p.looping or self.voice.after)
        here, gone = SimpleNamespace(channel=self.room), SimpleNamespace(channel=None)
        with patch("cogs.music.time") as clock:
            clock.monotonic.return_value = 0
            await music.check_idle()
            clock.monotonic.return_value = 3600
            await music.check_idle()
            self.assertTrue(self.voice.connected)
            await self.request("C", False)
            self.assertEqual(self.voice.started, [A, C])
            await self.voice.end()
            self.room.members = [music.bot.user, SimpleNamespace(bot=True)]
            await music.on_voice_state_update(self.user, here, gone)
            clock.monotonic.return_value = 3899
            await music.check_idle()
            self.assertTrue(self.voice.connected)
            # Return and leave between two checks, restarting the entire countdown.
            self.room.members.append(self.user)
            await music.on_voice_state_update(self.user, gone, here)
            self.room.members.pop()
            await music.on_voice_state_update(self.user, here, gone)
            clock.monotonic.return_value = 4198.99
            await music.check_idle()
            self.assertTrue(self.voice.connected)
            clock.monotonic.return_value = 4199
            await music.check_idle()
            self.assertFalse(self.voice.connected)
            self.assertIsNone(p.voice)

    async def test_denied(self):
        self.room.permissions_for.return_value = discord.Permissions.none()
        with self.assertRaisesRegex(MusicError, "Speak"):
            await self.request("A")
        self.voice.channel = SimpleNamespace(id=234)
        with self.assertRaisesRegex(MusicError, "cùng phòng"):
            await self.request("A")
        self.user.voice = None
        with self.assertRaisesRegex(MusicError, "vào một phòng"):
            await self.request("A")

    async def test_control_panel_permissions_and_updates(self):
        await self.request("A")
        await self.request("B")
        s = self.session
        s.panel = SimpleNamespace(edit=AsyncMock())
        s.can_attach = False
        await s.refresh()
        i = self.interaction
        i.guild_id = 10
        i.client = MagicMock()
        i.client.store.rule.return_value = None
        i.response = SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock())
        self.assertIsInstance(s.controls, Controls)
        self.assertIn("pause", s.controls.buttons)
        old = s.controls
        await old.buttons["pause"].callback(i)
        self.assertTrue(self.voice.is_paused())
        self.assertIn("resume", s.controls.buttons)
        await old.buttons["skip"].callback(i)
        self.assertEqual(s.player.current, A)
        await s.controls.buttons["resume"].callback(i)
        self.assertFalse(self.voice.is_paused())
        i.data = {"values": ["loop"]}
        await s.controls.options.callback(i)
        self.assertTrue(s.player.looping)
        i.client.store.rule.return_value = {"user:2"}
        i.user.roles = []
        i.data = {"values": ["stop"]}
        await s.controls.options.callback(i)
        i.client.store.rule.assert_called_with(10, "stop")
        self.assertTrue(self.voice.connected)
        i.client.store.rule.return_value = None
        await s.controls.buttons["skip"].callback(i)
        await asyncio.sleep(0)
        self.assertEqual(s.panel.edit.call_args.kwargs["view"].track.title, "B")
        await s.controls.options.callback(i)
        self.assertTrue(self.voice.connected)
        self.assertIs(s.player.voice, self.voice)
        self.assertFalse(s.player.current or s.player.queue)
        self.assertIsNone(s.controls)

    async def test_connect(self):
        self.guild.voice_client = None
        self.room.connect = AsyncMock(return_value=self.voice)
        await self.request("A")
        self.room.connect.assert_awaited_once()
        self.assertEqual(self.voice.started, [A])

    async def test_upload_button_and_bound_link_skip_picker(self):
        original = Track("1 hour", "test", "", "", source_link="https://www.youtube.com/watch?v=abcdefghijk")
        await self.request(original, False)
        self.search.find.assert_not_awaited()
        self.search.find.side_effect = None
        self.search.find.return_value = [original]
        await asyncio.wait_for(self.request("youtu.be/abcdefghijk"), 2)
        self.assertEqual(self.session.player.current, original)
        self.assertEqual(list(self.session.player.queue), [original])
        self.interaction.edit_original_response.assert_not_awaited()

    async def test_play_joins_before_failed_search_and_waits_for_retry(self):
        self.guild.voice_client = None
        async def connect(**kwargs):
            self.guild.voice_client = self.voice
            return self.voice
        self.room.connect = AsyncMock(side_effect=connect)

        async def missing(q, **kwargs):
            self.assertIs(self.session.player.voice, self.voice)
            raise MusicError("Không tìm thấy")

        self.search.find.side_effect = missing
        with self.assertRaisesRegex(MusicError, "Không tìm thấy"):
            await self.request("Missing", False)
        p = self.session.player
        self.assertTrue(self.voice.connected)
        self.room.members = [SimpleNamespace(bot=False)]
        self.assertFalse(self.session.room_expired(self.room, 0))
        self.assertFalse(self.session.room_expired(self.room, 600))
        self.search.find.side_effect = None
        self.search.find.return_value = [A]
        await self.request("A", False)
        self.room.connect.assert_awaited_once()
        self.assertEqual(p.current, A)

    async def test_play_checks_voice_before_lookup_and_before_playback(self):
        self.room.permissions_for.return_value = discord.Permissions.none()
        with self.assertRaisesRegex(MusicError, "Speak"):
            await self.request("A", False)
        self.search.find.assert_not_awaited()
        self.room.permissions_for.return_value = discord.Permissions.all()
        async def leave(q, **kwargs):
            self.user.voice = None
            return [A]
        self.search.find.side_effect = leave
        with self.assertRaisesRegex(MusicError, "vào một phòng"):
            await self.request("A", False)
        self.assertFalse(self.voice.started)

    async def test_single_approximate_match_requires_confirmation(self):
        await self.request("A")
        self.search.find.side_effect = None
        self.search.find.return_value = [song("Attic Secrets")]
        task = asyncio.create_task(self.request("Atic Secrets", False))
        await asyncio.sleep(0)
        self.assertEqual(self.session.player.current, A)
        picker = self.session.picker
        self.assertIsNotNone(picker)
        menu = picker.children[0]
        menu._values = ["0"]
        click = SimpleNamespace(user=self.user, response=SimpleNamespace(defer=AsyncMock()))
        await menu.callback(click)
        await asyncio.wait_for(task, 2)
        self.assertEqual(self.session.player.current.title, "Attic Secrets")

    async def test_failed_search_keeps_playing(self):
        await self.request("A")
        self.search.find.side_effect = MusicError("Không tìm thấy")
        with self.assertRaises(MusicError):
            await self.request("B", False)
        self.assertEqual(self.session.player.current, A)
        self.assertIsNotNone(self.voice.after)

    async def test_serializes_requests(self):
        gate = asyncio.Event()

        async def slow(q, **kwargs):
            if q == "A":
                await gate.wait()
            return [song(q)]

        self.search.find.side_effect = slow
        a = asyncio.create_task(self.request("A"))
        b = asyncio.create_task(self.request("B"))
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(a, b)
        self.assertEqual(self.session.player.current, A)
        self.assertEqual(list(self.session.player.queue), [B])

    async def test_stop_during_search(self):
        gate = asyncio.Event()

        async def slow(q, **kwargs):
            await gate.wait()
            return [song(q)]

        self.search.find.side_effect = slow
        pending = asyncio.create_task(self.request("A", False))
        await asyncio.sleep(0)
        self.session.clear(keep_voice=True)
        self.assertTrue(self.voice.connected)
        gate.set()
        with self.assertRaisesRegex(MusicError, "hủy"):
            await pending
        self.assertFalse(self.voice.started)

    async def test_stop_during_selection(self):
        self.search.find.side_effect = None
        self.search.find.return_value = [A, B]
        task = asyncio.create_task(self.request("test"))
        await asyncio.sleep(0)
        self.assertIsNotNone(self.session.picker)
        self.session.clear(keep_voice=True)
        self.assertTrue(self.voice.connected)
        with self.assertRaisesRegex(MusicError, "hủy"):
            await task
        self.assertFalse(self.voice.started)


class BotTests(unittest.IsolatedAsyncioTestCase):
    def test_canonical_links_and_rejection(self):
        expected = "https://www.youtube.com/watch?v=abcdefghijk"
        for url in ("youtu.be/abcdefghijk?si=123", "https://music.youtube.com/watch?v=abcdefghijk&list=123",
                    "https://www.youtube.com/shorts/abcdefghijk"):
            self.assertEqual(media_link(url), expected)
        spotify = "https://open.spotify.com/track/" + "a"*22
        self.assertEqual(media_link(spotify.replace("/track/", "/intl-vi/track/") + "?si=x"), spotify)
        for bad in ("file:///tmp/x", "https://youtu.be.example.org/abcdefghijk",
                    "https://open.spotify.com/playlist/123", "https://youtube.com/watch?v=bad"):
            with self.assertRaises(MusicError):
                media_link(bad)

    async def test_link_metadata_never_supplies_audio(self):
        s = Search(None)
        link = "https://youtu.be/abcdefghijk"
        ref = Reference(media_link(link), "Someone - Attic Secrets (Official Audio)", "Someone",
                        "Album", "3:22", "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg")
        s.metadata = AsyncMock(return_value=ref)
        original = song("Attic Secrets")
        s.catalogue = AsyncMock(return_value=[original])
        match, = await s.find(link)
        self.assertEqual(match.url, original.url)
        self.assertEqual(match.page, original.page)
        self.assertEqual(reference_card(match.reference).fields[-1].value, "3:22")
        p = Player(lambda _: None, source=lambda t:t)
        p.voice = Voice()
        p.submit(match, False)
        self.assertEqual(music_card(p).thumbnail.url, ref.cover)
        s.catalogue.return_value = [A]
        with self.assertRaises(MusicError):
            await s.find(link)

    async def test_youtube_fallback_deduplicates_and_caps_choices(self):
        s = Search(None)
        s.catalogue = AsyncMock(return_value=[
            Track(str(n), "Test", f"https://example.org/{n}.mp3", "https://example.org") for n in range(8)
        ])
        refs = [Reference("https://www.youtube.com/watch?v=abcdefghijk", str(n)) for n in range(8)]
        s.youtube_titles = AsyncMock(return_value=[refs[0], *refs])
        self.assertEqual([t.title for t in await s.find("unknown")], list("01234"))

    async def test_commands(self):
        async with MusicBot() as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await bot.setup_hook()
            commands = {c.name: c for c in bot.tree.get_commands()}
            self.assertEqual(set(commands), {"play", "stop", "queue", "loop", "upload"})
            self.assertTrue(all(c.guild_only for c in commands.values()))
            self.assertTrue(commands["play"].parameters[0].required)
            self.assertFalse(commands["queue"].parameters[0].required)
            for name in ("play", "queue"):
                options = commands[name].to_dict(bot.tree)["options"]
                self.assertTrue(options[0]["autocomplete"])
                self.assertEqual(options[1]["name"], "nguon")
                self.assertEqual([c["value"] for c in options[1]["choices"]],
                                 ["auto", "library", "online", "youtube", "spotify"])
            self.assertEqual(commands["upload"].parameters[0].type, discord.AppCommandOptionType.attachment)
            self.assertTrue(bot.intents.members and bot.intents.voice_states)

    async def test_autocomplete_from_online_cache(self):
        search = Search(None)
        search.cache["test"] = [song("Attic Secrets"), song("Aria")]
        self.assertEqual(await search.suggest("Attic Se"), [song("Attic Secrets")])
        self.assertEqual(len(await search.suggest("")), 2)

    @patch("cogs.welcome.WELCOME_CHANNEL_ID", None)
    async def test_welcome_and_ignore_bots(self):
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        guild = SimpleNamespace(system_channel=channel, name="Test", me=None)
        member = SimpleNamespace(bot=False, guild=guild, mention="<@123>")
        welcome = Welcome()
        await welcome.on_member_join(member)
        member.bot = True
        await welcome.on_member_join(member)
        channel.send.assert_awaited_once()
        self.assertIn("<@123>", channel.send.call_args.args[0])

    def test_search_and_source_validation(self):
        self.assertEqual(normalize(" ĐƯỜNG  về! "), "duong ve")
        self.assertEqual(rank("aria", [song("Variation"), song("Aria")])[0].title, "Aria")
        self.assertEqual(rank("???", [A]), [])
        with self.assertRaises(ValueError):
            freepd({"sha": "unexpected"})
        with self.assertRaises(ValueError):
            goldberg({"metadata": {"identifier": "unexpected"}})
