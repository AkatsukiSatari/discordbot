import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.music import Session
from cogs.welcome import Welcome
from main import MusicBot
from music.player import Player
from music.search import MusicError, Search, Track, freepd, goldberg, normalize, rank


def song(name):
    return Track(name, "test", "https://example.org/audio", "https://example.org")


A, B, C = map(song, "ABC")


class Voice:
    def __init__(self):
        self.started = []
        self.after = None
        self.connected = True

    def is_connected(self):
        return self.connected

    def play(self, source, *, after):
        assert self.after is None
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

    async def test_idle_and_empty(self):
        p = self.player
        self.assertTrue(p.expired(False, p.idle_since + 60))
        p.submit(A, False)
        self.assertFalse(p.expired(True, 10))
        self.assertFalse(p.expired(False, 55))
        self.assertFalse(p.expired(True, 63))
        self.assertTrue(p.expired(True, 123))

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
        self.interaction = SimpleNamespace(user=self.user, guild=self.guild,
                                           channel=None, edit_original_response=AsyncMock())
        self.session = Session()
        self.session.player.source = lambda t: t
        self.search = SimpleNamespace(find=AsyncMock(side_effect=lambda q: [song(q)]))

    async def request(self, q, enqueue=True):
        return await self.session.request(self.interaction, q, enqueue, self.search)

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

    async def test_connect(self):
        self.guild.voice_client = None
        self.room.connect = AsyncMock(return_value=self.voice)
        await self.request("A")
        self.room.connect.assert_awaited_once()
        self.assertEqual(self.voice.started, [A])

    async def test_failed_search_keeps_playing(self):
        await self.request("A")
        self.search.find.side_effect = MusicError("Không tìm thấy")
        with self.assertRaises(MusicError):
            await self.request("B", False)
        self.assertEqual(self.session.player.current, A)
        self.assertIsNotNone(self.voice.after)

    async def test_serializes_requests(self):
        gate = asyncio.Event()

        async def slow(q):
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

        async def slow(q):
            await gate.wait()
            return [song(q)]

        self.search.find.side_effect = slow
        pending = asyncio.create_task(self.request("A"))
        await asyncio.sleep(0)
        await self.session.disconnect(self.guild)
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
        await self.session.disconnect(self.guild)
        with self.assertRaisesRegex(MusicError, "hủy"):
            await task
        self.assertFalse(self.voice.started)


class BotTests(unittest.IsolatedAsyncioTestCase):
    async def test_commands(self):
        async with MusicBot() as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await bot.setup_hook()
            commands = {c.name: c for c in bot.tree.get_commands()}
            self.assertEqual(set(commands), {"play", "stop", "queue", "loop"})
            self.assertTrue(all(c.guild_only for c in commands.values()))
            self.assertTrue(commands["play"].parameters[0].required)
            self.assertFalse(commands["queue"].parameters[0].required)
            for name in ("play", "queue"):
                self.assertTrue(commands[name].to_dict(bot.tree)["options"][0]["autocomplete"])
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
