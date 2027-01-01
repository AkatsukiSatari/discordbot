import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, PropertyMock, call, patch

import discord

from cogs.polls import Polls, build_poll
from main import MusicBot
from storage import Store


@patch("config.TEST_GUILD_ID", None)
class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_register_once_and_rejoin(self):
        guild = discord.Object(id=123)
        async with MusicBot(welcome=False) as bot:
            await bot.setup_hook()
            bot.tree.sync = AsyncMock(return_value=bot.guild_commands)
            with patch.object(MusicBot, "guilds", new_callable=PropertyMock, return_value=[guild]):
                await bot.sync_commands()
                await bot.sync_commands()
                self.assertEqual(bot.tree.sync.await_args_list, [call(guild=guild), call()])
                self.assertIsNone(bot.tree.get_command("poll"))
                self.assertIsNone(bot.tree.get_command("endpoll"))
                end = bot.tree.get_command("endpoll", guild=guild)
                self.assertIs(end.binding, bot.polls)
                self.assertIsNone(end.default_permissions)
                self.assertTrue(bot.tree.get_command("quyen", guild=guild).default_permissions.administrator)
                self.assertTrue(end.to_dict(bot.tree)["options"][0]["autocomplete"])
                poll = bot.tree.get_command("poll", guild=guild)
                self.assertIs(poll.binding, bot.polls)
                self.assertEqual([p.name for p in poll.parameters],
                                 ["cau_hoi", "lua_chon", "so_gio", "chon_nhieu", "kenh", "kenh_ket_qua"])
                await bot.on_guild_remove(guild)
                self.assertIsNone(bot.tree.get_command("endpoll", guild=guild))
                await bot.on_guild_join(guild)
                self.assertEqual(bot.tree.sync.await_count, 3)

    async def test_retry_missing_registration(self):
        guild = discord.Object(id=456)
        async with MusicBot() as bot:
            await bot.setup_hook()
            bot.tree.sync = AsyncMock(side_effect=[[bot.polls.poll], bot.guild_commands, []])
            with patch.object(MusicBot, "guilds", new_callable=PropertyMock, return_value=[guild]):
                with self.assertLogs("main", level="ERROR"):
                    await bot.sync_commands()
                bot.tree.sync.assert_awaited_once_with(guild=guild)
                await bot.sync_commands()
                self.assertEqual(bot.tree.sync.await_count, 3)

    async def test_test_guild_only(self):
        guild = discord.Object(id=789)
        async with MusicBot() as bot:
            await bot.setup_hook()
            bot.tree.sync = AsyncMock(return_value=bot.guild_commands)
            with patch("config.TEST_GUILD_ID", guild.id):
                await bot.sync_guild_commands(discord.Object(id=999))
                await bot.sync_guild_commands(guild)
            bot.tree.sync.assert_awaited_once_with(guild=guild)
            self.assertEqual(len(bot.tree.get_commands(guild=guild)), 17)
            for alias in ("upgrade", "upgarde"):
                self.assertIs(bot.tree.get_command(alias, guild=guild).get_command("fruit").binding, bot.fruits)
            self.assertEqual(bot.tree.get_command("ah", guild=guild).get_command("sell")
                             .get_command("fruit").qualified_name, "ah sell fruit")
            self.assertIsNotNone(bot.tree.get_command("upload", guild=guild))
            group = bot.tree.get_command("market", guild=guild)
            self.assertEqual({c.name for c in group.commands}, {"menu", "help", "pay", "top", "profile"})
            self.assertTrue(all(c.binding is bot.market for c in group.commands))


class EndPollTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        i = self.i = MagicMock()
        i.client.store = Store(":memory:")
        self.addCleanup(i.client.store.close)
        self.cog = Polls(i.client)
        i.guild_id, i.channel_id, i.client.user.id = 11, 22, 33
        i.channel.id = 22
        i.channel.name = "control"
        i.namespace.kenh = None
        i.response = AsyncMock()
        i.edit_original_response = AsyncMock()
        i.permissions = discord.Permissions.all()
        i.app_permissions = discord.Permissions.all()
        self.msg = self.make_message(123456789123456789)
        i.channel.fetch_message = AsyncMock(return_value=self.msg)

    def make_message(self, mid):
        msg = MagicMock()
        msg.id = mid
        msg.author.id = 33
        msg.jump_url = f"https://discord.com/channels/11/22/{mid}"
        msg.poll.is_finalised.return_value = False
        msg.created_at = discord.utils.utcnow()
        msg.poll.expires_at = msg.created_at + timedelta(hours=1)
        msg.poll.question = "Chọn ngày nào?"
        msg.end_poll = AsyncMock()
        return msg

    async def end(self, value):
        await Polls.endpoll.callback(self.cog, self.i, value)
        return self.i.edit_original_response.call_args.kwargs["content"]

    async def test_close_by_link(self):
        text = await self.end(self.msg.jump_url)
        self.i.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        self.i.channel.fetch_message.assert_awaited_once_with(self.msg.id)
        self.msg.end_poll.assert_awaited_once()
        self.assertIn(self.msg.jump_url, text)

    async def test_early_rejection(self):
        for value in ["?", "https://example.org", self.msg.jump_url.replace("/22/", "/23/"),
                      self.msg.jump_url.replace("/11/", "/12/")]:
            await self.end(value)
        self.i.permissions.read_message_history = False
        await self.end(str(self.msg.id))
        self.i.channel.fetch_message.assert_not_awaited()

    async def test_cannot_close_others_or_finished(self):
        self.msg.author.id = 99
        await self.end(str(self.msg.id))
        self.msg.author.id = 33
        self.msg.poll.is_finalised.return_value = True
        await self.end(str(self.msg.id))
        self.msg.poll.is_finalised.return_value = False
        self.msg.poll.expires_at = discord.utils.utcnow() - timedelta(seconds=1)
        await self.end(str(self.msg.id))
        self.msg.poll = None
        await self.end(str(self.msg.id))
        self.msg.end_poll.assert_not_awaited()

    async def test_suggest_and_select_exact_poll(self):
        other = self.make_message(self.msg.id + 1)
        closed = self.make_message(self.msg.id + 2)
        closed.poll.is_finalised.return_value = True
        foreign = self.make_message(self.msg.id + 3)
        foreign.author.id = 99
        self.i.channel.history.return_value.__aiter__.return_value = [other, closed, foreign, self.msg]
        options = await self.cog.suggest_polls(self.i, "NGÀY")
        self.assertEqual([x.value for x in options], [str(other.id), str(self.msg.id)])
        self.assertNotEqual(options[0].name, options[1].name)
        await self.end(options[1].value)
        self.i.channel.fetch_message.assert_awaited_once_with(self.msg.id)
        self.msg.end_poll.assert_awaited_once()
        other.end_poll.assert_not_awaited()


class PollTests(unittest.IsolatedAsyncioTestCase):
    def test_choices(self):
        p = build_poll("Ngày nào?", " Thứ bảy | Chủ nhật ", 48, True)
        self.assertTrue(p.multiple)
        self.assertEqual([a.text for a in p.answers], ["Thứ bảy", "Chủ nhật"])
        self.assertEqual(p.duration.total_seconds(), 48 * 3600)

    def test_invalid(self):
        for choices in ["A", "a| A", "A||B", "A|" + "x"*56, "|".join(map(str, range(11)))]:
            with self.assertRaises(ValueError):
                build_poll("?", choices, 24, False)

    async def test_command(self):
        i = MagicMock()
        i.channel = MagicMock(spec=discord.TextChannel)
        i.channel.id = i.channel_id = 22
        i.channel.guild.id = i.guild_id = 11
        i.user.id = 1234
        i.client.store = Store(":memory:")
        self.addCleanup(i.client.store.close)
        cog = Polls(i.client)
        i.channel.send = AsyncMock()
        i.channel.send.return_value.id = 1001
        i.channel.send.return_value.poll = None
        i.response = AsyncMock()
        i.edit_original_response = AsyncMock()
        i.permissions = discord.Permissions.all()
        i.app_permissions = discord.Permissions.all()
        i.app_permissions.send_polls = False
        await Polls.poll.callback(cog, i, "Ngày nào?", "A|B")
        i.channel.send.assert_not_awaited()
        self.assertTrue(i.response.send_message.call_args.kwargs["ephemeral"])
        i.app_permissions.send_polls = True
        await Polls.poll.callback(cog, i, "Ngày nào?", "A|B")
        i.channel.send.assert_awaited_once()
        p = i.channel.send.call_args.kwargs["poll"]
        self.assertFalse(p.multiple)
        self.assertEqual(p.duration.days, 1)
