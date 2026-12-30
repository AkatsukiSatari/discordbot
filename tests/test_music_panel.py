import asyncio
import json
import unittest
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.http import handle_message_parameters
from PIL import Image

from cogs.music import Session
from cogs.music_panel import Browse, Controls, Playlists, Settings, TrackList
from music.search import MusicError, Track


def song(title, requester=45):
    return Track(title, "Test", "https://example.org/audio", "https://example.org/track",
                 duration="2:37", requester=requester)


class MusicPanelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = Session()
        self.p = self.session.player
        self.p.source = lambda track: track
        self.room = MagicMock(spec=discord.VoiceChannel, id=55)
        self.voice = self.p.voice = MagicMock(channel=self.room)
        self.voice.is_paused.return_value = False
        self.voice.is_connected.return_value = True
        self.p.submit(song("Sunrise"), False)
        self.i = i = MagicMock()
        i.guild_id = 12
        i.guild.voice_client = self.voice
        i.user.voice.channel = self.room
        i.user.id = 63
        i.user.roles = []
        i.client.store.rule.return_value = None
        i.client.user.display_avatar.url = "https://example.org/avatar.jpg"
        i.app_permissions.attach_files = True
        i.response.send_message = AsyncMock()
        i.response.send_modal = AsyncMock()
        i.response.defer = AsyncMock()
        i.response.edit_message = AsyncMock()
        i.edit_original_response = AsyncMock(return_value=SimpleNamespace(id=70))
        i.channel.get_partial_message.return_value = SimpleNamespace(edit=AsyncMock())

    async def test_v2_payload_layout_and_cover(self):
        def inspect(**kwargs):
            with handle_message_parameters(**kwargs) as params:
                self.assertEqual(params.files[0].filename, "cover.jpg")
                with Image.open(BytesIO(params.files[0].fp.read())) as cover:
                    self.assertEqual(cover.size, (640, 640))
                data = json.loads(params.multipart[0]["value"])
                self.assertTrue(data["flags"] & (1 << 15))
                self.assertEqual(data["allowed_mentions"]["parse"], [])
                self.assertFalse(data["content"] or data["embeds"])
                container, = data["components"]
                self.assertEqual(container["type"], 17)
                parts = container["components"]
                self.assertEqual([c["type"] for c in parts], [10, 12, 10, 14, 1, 1, 1])
                self.assertEqual(parts[0]["content"], "`01` · <@45>")
                self.assertEqual(parts[1]["items"][0]["media"]["url"], "attachment://cover.jpg")
                self.assertEqual(parts[2]["content"], "## Sunrise\nTest\n-# 2:37")
                self.assertEqual(len(parts[4]["components"]), 5)
                self.assertEqual(parts[5]["components"][0]["placeholder"], "Player options")
                self.assertEqual([c.get("label") for c in parts[6]["components"]],
                                 ["Playlists", "Browse", "Player", None])
            return SimpleNamespace(id=70)

        self.i.edit_original_response.side_effect = inspect
        await self.session.show(self.i)
        view = self.session.controls
        self.assertTrue(view.buttons["previous"].disabled)
        self.assertTrue(view.buttons["shuffle"].disabled)
        self.assertIsInstance(view, discord.ui.LayoutView)
        self.assertLessEqual(len(list(view.walk_children())), 40)

    async def test_controls_previous_replay_shuffle_and_queue(self):
        p = self.p
        p.submit(song("Next", 78), True)
        p.submit(song("Last", 79), True)
        self.session.can_attach = False
        self.session.panel = SimpleNamespace(edit=AsyncMock())
        await self.session.refresh()
        with patch("music.player.random.shuffle", return_value=None):
            await self.session.controls.buttons["shuffle"].callback(self.i)
        self.assertEqual([t.title for t in p.queue], ["Last", "Next"])
        self.assertEqual(p.position, 1)
        self.assertEqual(p.current.title, "Sunrise")
        await self.session.controls.buttons["queue"].callback(self.i)
        data = self.i.response.send_message.call_args.kwargs
        self.assertTrue(data["ephemeral"])
        self.assertIn("<@79>", data["embed"].description)
        p.skip()
        await asyncio.sleep(0)
        self.assertEqual(p.position, 2)
        self.assertIn("<@79>", str(self.session.controls.to_components()))
        self.assertFalse(self.session.controls.buttons["previous"].disabled)
        p.toggle()
        await self.session.controls.buttons["previous"].callback(self.i)
        self.assertFalse(p.looping)
        self.assertEqual((p.current.title, p.position, p.current.requester), ("Sunrise", 1, 45))
        self.assertEqual([t.title for t in p.queue], ["Last", "Next"])
        self.i.data = {"values": ["replay"]}
        await self.session.controls.options.callback(self.i)
        self.assertEqual(self.voice.play.call_count, 4)
        self.assertEqual((p.position, len(p.history)), (1, 0))
        self.assertEqual(len(p.queue), 2)

    async def test_quota_and_history_cleanup(self):
        with self.assertRaises(MusicError):
            self.p.previous()
        self.p.submit(song("Second"), False)
        for n in range(100):
            self.p.submit(song(str(n)), True)
        with self.assertRaises(MusicError):
            self.p.previous()
        self.assertEqual(self.p.current.title, "Second")
        self.p.reset()
        self.assertFalse(self.p.queue or self.p.history or self.p.position)

    async def test_new_panel_retires_old_v2_panel(self):
        self.i.app_permissions.attach_files = False
        await self.session.show(self.i)
        first, old_view = self.session.panel, self.session.controls
        self.assertIn("https://example.org/avatar.jpg", str(old_view.to_components()))
        self.i.channel.get_partial_message.return_value = SimpleNamespace(edit=AsyncMock())
        self.p.submit(replace(song("Second"), cover="https://example.org/cover.png"), False)
        await self.session.show(self.i)
        self.assertTrue(old_view.is_finished())
        self.assertIn("https://example.org/cover.png", str(self.session.controls.to_components()))
        kwargs = first.edit.call_args.kwargs
        self.assertNotIn("content", kwargs)
        self.assertTrue(kwargs["view"].has_components_v2())
        self.assertEqual(kwargs["attachments"], [])
        self.p.skip()
        await asyncio.sleep(0)
        self.assertIsNone(self.session.controls)
        self.assertIn("Đã hết nhạc", str(self.session.panel.edit.call_args.kwargs["view"].to_components()))

    async def test_browse_settings_and_permissions(self):
        s, i = self.session, self.i
        s.controls = Controls(s, "https://example.org/a")
        await s.controls.buttons["browse"].callback(i)
        modal = i.response.send_modal.call_args.args[0]
        self.assertIsInstance(modal, Browse)
        modal.query._value = "My music"
        cog = i.client.get_cog.return_value
        cog.request = AsyncMock()
        await modal.on_submit(i)
        cog.request.assert_awaited_once_with(i, "My music", True)
        await s.controls.buttons["settings"].callback(i)
        settings = i.response.send_message.call_args.kwargs["view"]
        self.assertIsInstance(settings, Settings)
        self.assertTrue(await settings.interaction_check(i))
        await settings.cover.callback(i)
        self.assertFalse(s.show_cover)
        i.client.store.rule.return_value = set()
        await s.controls.buttons["playlists"].callback(i)
        self.assertIn("/queue", i.response.send_message.call_args.args[0])
        i.client.store.rule.return_value = None
        i.user.voice.channel = MagicMock(spec=discord.VoiceChannel, id=99)
        await s.controls.buttons["settings"].callback(i)
        self.assertIn("cùng phòng", i.response.send_message.call_args.args[0])

    async def test_stop_during_render_cannot_restore_controls(self):
        s = self.session
        s.can_attach = False
        entered = asyncio.Event()
        release = asyncio.Event()

        async def delayed_edit(**kwargs):
            entered.set()
            await release.wait()

        panel = s.panel = SimpleNamespace(edit=AsyncMock(side_effect=delayed_edit))
        updating = asyncio.create_task(s.refresh())
        await asyncio.wait_for(entered.wait(), 2)
        s.clear()
        release.set()
        await asyncio.wait_for(updating, 2)
        await asyncio.sleep(0)
        self.assertIsNone(s.controls)
        self.assertIsNone(s.panel)
        self.assertIn("Đã dừng", str(panel.edit.call_args.kwargs["view"].to_components()))

    async def test_playlist_pages_enqueue_and_revoke(self):
        s, i = self.session, self.i
        s.controls = Controls(s, None)
        await s.controls.buttons["playlists"].callback(i)
        menu = i.response.send_message.call_args.kwargs["view"]
        self.assertIsInstance(menu, Playlists)
        i.client.get_cog.return_value.search.local.return_value = [song(str(k)) for k in range(11)]
        i.data = {"values": ["library"]}
        await menu.pick.callback(i)
        view = i.edit_original_response.call_args.kwargs["view"]
        self.assertIsInstance(view, TrackList)
        self.assertEqual(len(view.add.options), 10)
        await view.forward.callback(i)
        self.assertTrue(view.forward.disabled)
        self.assertEqual(len(view.add.options), 1)
        i.data = {"values": ["10"]}
        await view.add.callback(i)
        self.assertEqual(self.p.queue[0].title, "10")
        self.assertEqual(self.p.queue[0].requester, 63)
        i.client.store.rule.return_value = set()
        self.assertFalse(await view.interaction_check(i))
        i.client.store.rule.return_value = None
        s.clear(keep_voice=True)
        self.assertFalse(await view.interaction_check(i))
