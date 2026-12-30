import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, call, patch

import discord

from dotenv import dotenv_values

import config
from main import MusicBot, run_bot


class FirstRunTests(unittest.IsolatedAsyncioTestCase):
    @patch("config.sys.stdin.isatty", return_value=True)
    @patch("config.getpass.getpass", return_value="test.only.dummy")
    def test_hidden_input(self, prompt, terminal):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(config._console_token(), "test.only.dummy")
            prompt.return_value = "bad\nEXTRA=value"
            with self.assertRaises(SystemExit):
                config._console_token()
        self.assertNotIn("test.only.dummy", out.getvalue())

    def test_input_validation(self):
        self.assertEqual(config.clean_token(" Bot  fake.only.test\n"), "fake.only.test")
        for text in ("", "12345", "public-key", "abc.def", "a.b.", "a.b.c\nEXTRA=bad"):
            with self.assertRaises(ValueError):
                config.clean_token(text)

    @patch("config.TOKEN", "old.invalid.test")
    @patch("config.prompt_token", return_value="new.fake.test")
    @patch("main.MusicBot")
    def test_prompt_after_rejection(self, bot, prompt):
        bot.return_value.run.side_effect = [discord.LoginFailure(), None]
        with self.assertLogs("main", level="WARNING") as logs:
            run_bot()
        self.assertNotIn("old.invalid.test", str(logs.output))
        prompt.assert_called_once_with(rejected=True)
        self.assertEqual(bot.call_args_list, [call(save_on_login=False, welcome=True),
                                             call(save_on_login=True, welcome=True)])
        bot.return_value.run.assert_called_with("new.fake.test", log_handler=None)

    @patch("config.TOKEN", "dummy.test.token")
    @patch("main.MusicBot")
    def test_music_survives_missing_member_intent(self, bot):
        bot.return_value.run.side_effect = [discord.PrivilegedIntentsRequired(None), None]
        with self.assertLogs("main", level="WARNING"):
            run_bot()
        self.assertEqual(bot.call_args_list, [call(save_on_login=False, welcome=True),
                                             call(save_on_login=False, welcome=False)])

    async def test_voice_without_member_intent(self):
        async with MusicBot(welcome=False) as bot:
            bot.tree.sync = AsyncMock(return_value=[])
            await bot.setup_hook()
            self.assertIsNone(bot.get_cog("Welcome"))
            self.assertTrue(bot.intents.voice_states)
            self.assertFalse(bot.intents.members)
            self.assertEqual(len(bot.tree.get_commands()), 5)
            self.assertIsNotNone(bot.tree.get_command("upload"))
            self.assertIsNotNone(bot.get_cog("Polls"))

    async def test_save_after_login_preserves_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / ".env"
            target.write_text("DISCORD_TOKEN=\nWELCOME_CHANNEL_ID=456\n", encoding="utf8")
            with patch.object(config, "ENV_FILE", target):
                async with MusicBot(save_on_login=True) as bot:
                    bot.tree.sync = AsyncMock(return_value=[])
                    bot.http.token = "test.only.dummy"
                    self.assertFalse(dotenv_values(target)["DISCORD_TOKEN"])
                    await bot.setup_hook()
                    self.assertEqual(dotenv_values(target), {
                        "DISCORD_TOKEN": "test.only.dummy", "WELCOME_CHANNEL_ID": "456",
                    })
