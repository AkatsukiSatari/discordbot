from datetime import timedelta
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.access import Access, AccessMenu, AccessTree, allowed, target_keys
from cogs.polls import Polls, summary
from storage import Store


def interaction(db):
    i = MagicMock()
    i.guild_id = i.guild.id = 11
    i.channel_id = i.channel.id = 22
    i.user.id = 44
    i.user.roles = []
    i.client.user.id = 55
    i.client.store = db
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.autocomplete = AsyncMock()
    i.response.defer = AsyncMock()
    i.response.is_done.return_value = False
    i.edit_original_response = AsyncMock()
    i.permissions = discord.Permissions.all()
    i.app_permissions = discord.Permissions.all()
    i.namespace.kenh = None
    i.type = discord.InteractionType.application_command
    return i


class AccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Store(":memory:")
        self.addCleanup(self.db.close)
        self.i = interaction(self.db)
        self.cog = Access()

    def refreshed(self):
        return self.i.response.edit_message.call_args.kwargs["view"]

    async def test_upload_access(self):
        self.assertTrue(allowed(self.i, "upload"))
        self.i.permissions = discord.Permissions.none()
        self.assertFalse(allowed(self.i, "upload"))
        self.db.set_rule(11, "upload", {"user:44"})
        self.assertTrue(allowed(self.i, "upload"))
        self.i.guild_id = 22
        self.assertFalse(allowed(self.i, "upload"))

    async def test_menu_multi_member_role_remove_reset(self):
        i = self.i
        member = MagicMock(spec=discord.Member)
        member.id, member.guild.id = i.user.id, 11
        role = MagicMock(spec=discord.Role)
        role.id, role.guild.id = 88, 11
        role.is_default.return_value = False
        await self.cog.quyen.callback(self.cog, i)
        reply = i.response.send_message.call_args.kwargs
        self.assertTrue(reply["ephemeral"])
        menu = reply["view"]
        self.assertEqual(len(menu.choose.options), 15)
        self.assertIn("upload", [option.value for option in menu.choose.options])
        self.assertIn("market", [option.value for option in menu.choose.options])
        self.assertEqual(menu.people.max_values, 25)
        self.assertTrue(menu.add.disabled and menu.remove.disabled)
        menu.people._values = [member, role]
        await menu.people.callback(i)
        selected = self.refreshed()
        self.assertIsNone(self.db.rule(11, "poll"))
        self.assertFalse(selected.add.disabled)
        self.assertEqual(len(selected.people.default_values), 2)
        await selected.add.callback(i)
        self.assertEqual(self.db.rule(11, "poll"), {"user:44", "role:88"})
        self.assertTrue(allowed(i, "poll"))
        i.user.id = 999
        self.assertFalse(allowed(i, "poll"))
        self.assertTrue(allowed(i, "play"))
        i.guild_id = 12
        self.assertTrue(allowed(i, "poll"))
        i.guild_id = 11
        i.user.roles = [role]
        self.assertTrue(allowed(i, "poll"))
        i.user.id = 44
        menu = self.refreshed()
        menu.people._values = [member, role]
        await menu.people.callback(i)
        self.assertFalse(self.refreshed().remove.disabled)
        await self.refreshed().remove.callback(i)
        self.assertFalse(allowed(i, "poll"))
        self.assertEqual(self.db.rule(11, "poll"), set())
        await self.refreshed().restore.callback(i)
        self.assertEqual(self.db.rule(11, "poll"), set())
        self.assertTrue(self.refreshed().reset)
        await self.refreshed().restore.callback(i)
        self.assertIsNone(self.db.rule(11, "poll"))
        self.assertTrue(allowed(i, "poll"))

    async def test_multiple_batches_pages_and_switch(self):
        i = self.i
        first = {f"user:{n}" for n in range(100, 125)}
        second = {f"role:{n}" for n in range(300, 325)}
        self.db.set_rule(11, "play", first)
        view = AccessMenu(i, command="play", selected=second)
        self.assertEqual(len(view.to_components()[1]["components"][0]["default_values"]), 25)
        await view.add.callback(i)
        self.assertEqual(self.db.rule(11, "play"), first | second)
        view = self.refreshed()
        self.assertEqual(view.pages, 2)
        self.assertFalse(view.next_page.disabled)
        await view.next_page.callback(i)
        view = self.refreshed()
        self.assertEqual(view.page, 1)
        self.assertTrue(view.next_page.disabled)
        self.assertIn("<@124>", view.embed().fields[0].value)
        view.choose._values = ["endpoll"]
        await view.choose.callback(i)
        self.assertEqual(self.refreshed().command, "endpoll")
        self.assertEqual(self.refreshed().page, 0)
        self.assertTrue(self.refreshed().remove.disabled)

    async def test_only_owner_still_admin_and_no_overwrite(self):
        view = AccessMenu(self.i, selected={"user:1"})
        other = interaction(self.db)
        other.user.id = 45
        self.assertFalse(await view.interaction_check(other))
        self.assertTrue(await view.interaction_check(self.i))
        self.i.permissions.administrator = False
        self.assertFalse(await view.interaction_check(self.i))
        self.i.permissions.administrator = True
        self.db.set_rule(11, "poll", {"role:2"})
        await view.add.callback(self.i)
        self.assertEqual(self.db.rule(11, "poll"), {"role:2"})
        self.assertFalse(self.refreshed().selected)
        await self.refreshed().on_timeout()
        self.i.edit_original_response.assert_awaited_once()

    def test_invalid_selection(self):
        role = MagicMock(spec=discord.Role)
        role.guild.id = 11
        role.is_default.return_value = True
        with self.assertRaises(ValueError):
            target_keys([role], 11)
        role.is_default.return_value = False
        with self.assertRaises(ValueError):
            target_keys([role], 12)

    async def test_runtime_gate_and_autocomplete(self):
        i = self.i
        i.permissions = discord.Permissions.none()
        i.data = {"name": "quyen"}
        self.assertFalse(await AccessTree.interaction_check(None, i))
        i.response.send_message.assert_awaited_once()
        i.data = {"name": "endpoll"}
        i.type = discord.InteractionType.autocomplete
        self.assertFalse(await AccessTree.interaction_check(None, i))
        i.response.autocomplete.assert_awaited_once_with([])
        self.db.set_rule(11, "endpoll", {"user:44"})
        self.assertTrue(await AccessTree.interaction_check(None, i))
        self.assertFalse(allowed(i, "quyen"))

    def test_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.db"
            db = Store(file)
            db.set_rule(22, "play", {"role:33"})
            db.remember(22, 77, 42, "Vote", time.time() + 1000, 43, 1)
            db.close()
            db = Store(file)
            try:
                self.assertEqual(db.rule(22, "play"), {"role:33"})
                self.assertEqual(db.active(22)[0]["destination"], 43)
                self.assertIsNone(db.poll(23, 77))
            finally:
                db.close()


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Store(":memory:")
        self.addCleanup(self.db.close)
        self.i = i = interaction(self.db)
        self.cog = Polls(i.client)
        self.src, self.dest, self.alt = [self.channel(n) for n in (123, 234, 345)]
        channels = {c.id: c for c in (self.src, self.dest, self.alt)}
        i.guild.get_channel_or_thread.side_effect = channels.get
        i.guild.get_channel.side_effect = channels.get
        i.client.get_guild.return_value = i.guild
        i.guild.unavailable = False
        i.guild.fetch_member = AsyncMock(return_value=i.user)
        self.mid = 123456789123456789
        msg = self.msg = MagicMock()
        msg.id, msg.author.id, msg.guild.id = self.mid, 55, 11
        msg.jump_url = f"https://discord.com/channels/11/123/{self.mid}"
        msg.poll.expires_at = discord.utils.utcnow() + timedelta(hours=1)
        msg.poll.is_finalised.return_value = False
        msg.poll.question = "Lịch họp"
        msg.poll.answers = [MagicMock(text="A", vote_count=5), MagicMock(text="B", vote_count=5)]
        msg.poll.multiple = False
        msg.end_poll = AsyncMock(return_value=msg)
        self.src.fetch_message = AsyncMock(return_value=msg)
        self.src.send.return_value = msg

    def channel(self, cid):
        ch = MagicMock(spec=discord.TextChannel)
        ch.guild.id, ch.id, ch.name = 11, cid, f"room{cid}"
        ch.send = AsyncMock()
        ch.permissions_for.return_value = discord.Permissions.all()
        return ch

    async def create(self):
        await self.cog.poll.callback(self.cog, self.i, "Lịch họp", "A|B",
                                     kenh=self.src, kenh_ket_qua=self.dest)

    async def test_cross_channel_summary_override_and_no_duplicate(self):
        await self.create()
        self.src.send.assert_awaited_once()
        self.i.channel.send.assert_not_called()
        self.assertEqual(self.db.poll(11, self.mid)["destination"], self.dest.id)
        options = await self.cog.suggest_polls(self.i, "lịch")
        self.assertEqual(options[0].value, str(self.mid))
        self.msg.poll.is_finalised.side_effect = [False, True]
        await self.cog.endpoll.callback(self.cog, self.i, options[0].value, kenh_ket_qua=self.alt)
        self.msg.end_poll.assert_awaited_once()
        self.alt.send.assert_awaited_once()
        self.assertIn("đồng hạng", self.alt.send.call_args.args[0])
        self.dest.send.assert_not_awaited()
        self.assertIsNone(self.db.poll(11, self.mid))
        await self.cog.publish_due()
        self.alt.send.assert_awaited_once()

    async def test_legacy_link(self):
        await self.cog.endpoll.callback(self.cog, self.i, self.msg.jump_url)
        self.msg.end_poll.assert_awaited_once()
        self.i.channel.fetch_message.assert_not_called()

    async def test_unreadable_source(self):
        await self.create()
        self.src.permissions_for.return_value = discord.Permissions.none()
        self.i.channel.history.return_value.__aiter__.return_value = []
        self.assertEqual(await self.cog.suggest_polls(self.i, ""), [])
        await self.cog.endpoll.callback(self.cog, self.i, self.msg.jump_url)
        self.src.fetch_message.assert_not_awaited()

    async def test_no_post_or_close_with_invalid_destination(self):
        self.dest.permissions_for.return_value = discord.Permissions.none()
        await self.create()
        self.src.send.assert_not_awaited()
        await self.cog.endpoll.callback(self.cog, self.i, self.msg.jump_url, kenh_ket_qua=self.dest)
        self.msg.end_poll.assert_not_awaited()

    async def test_delayed_final_counts(self):
        await self.create()
        await self.cog.endpoll.callback(self.cog, self.i, str(self.mid))
        self.dest.send.assert_not_awaited()
        self.msg.poll.is_finalised.return_value = True
        await self.cog.publish_due()
        self.dest.send.assert_awaited_once()
        self.assertFalse(self.db.due())

    async def test_expired_automatic(self):
        self.db.remember(11, self.mid, self.src.id, "?", 0, self.dest.id, 44)
        self.msg.poll.is_finalised.return_value = True
        for a in self.msg.poll.answers:
            a.vote_count = 0
        await self.cog.publish_due()
        await self.cog.publish_due()
        self.dest.send.assert_awaited_once()
        self.assertIn("Không có phiếu", self.dest.send.call_args.args[0])

    async def test_permission_revoked_before_expiry(self):
        self.db.remember(11, self.mid, self.src.id, "?", 0, self.dest.id, 44)
        self.msg.poll.is_finalised.return_value = True
        self.dest.permissions_for.return_value = discord.Permissions.none()
        with self.assertLogs("cogs.polls", level="WARNING"):
            await self.cog.publish_due()
        self.dest.send.assert_not_awaited()
