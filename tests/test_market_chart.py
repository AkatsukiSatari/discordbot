import unittest
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image, ImageColor

from cogs.market import Dashboard, MarketCog
from market import Candle, COMPANIES, candles, quotes
from market_chart import DOWN, UP, FLAT, chart_png, color
from storage import Store


class CandleCharts(unittest.TestCase):
    def test_colors(self):
        self.assertEqual(color(Candle(10, 100, 107, 98, 105)), UP)
        self.assertEqual(color(Candle(11, 105, 108, 98, 100)), DOWN)
        self.assertEqual(color(Candle(12, 100, 103, 96, 100)), FLAT)

    def test_png_and_cache(self):
        q = 83271
        chart_png.cache_clear()
        data = chart_png(q, "KITSUNE", "board")
        self.assertIs(chart_png(q, "KITSUNE", "board"), data)
        self.assertEqual(chart_png.cache_info().hits, 1)
        self.assertNotEqual(data, chart_png(q+1, "KITSUNE", "board"))
        with Image.open(BytesIO(data)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertGreaterEqual(image.width, 1000)
            palette = {rgb for _, rgb in image.getcolors(1000000)}
            for ink in [UP, DOWN]:
                self.assertIn(ImageColor.getrgb(ink), palette)
        for code in COMPANIES:
            newest = chart_png(q, code, "reports", 11)
            oldest = chart_png(q, code, "reports", 0)
            self.assertNotEqual(newest, oldest)
            with Image.open(BytesIO(newest)) as image:
                self.assertEqual(image.format, "PNG")
                image.verify()


class ChartInteractionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.cog = MarketCog(store)
        i = self.i = MagicMock()
        i.guild_id, i.user.id = 123, 456
        i.app_permissions.attach_files = True
        i.response.send_message = AsyncMock()
        i.response.edit_message = AsyncMock()

    def check_image(self, payload, key):
        self.assertEqual(len(payload[key]), 1)
        upload = payload[key][0]
        self.addCleanup(upload.close)
        self.assertEqual(payload["embed"].image.url, "attachment://" + upload.filename)
        self.assertTrue(upload.fp.getvalue().startswith(b"\x89PNG"))
        return upload

    async def test_menu_report_inspect_and_remove(self):
        i = self.i
        await self.cog.market.get_command("menu").callback(self.cog, i)
        initial = i.response.send_message.call_args.kwargs
        board = initial["view"]
        board_file = self.check_image(initial, "files")
        self.assertTrue(initial["ephemeral"])
        self.assertIn("board", board_file.filename)
        self.assertNotIn(board.inspect_candle, board.children)
        board.company._values = ["DRAGON"]
        await board.company.callback(i)
        payload = i.response.edit_message.call_args.kwargs
        report = payload["view"]
        current = self.check_image(payload, "attachments")
        self.assertIn("DRAGON", current.filename)
        options = report.inspect_candle.options
        self.assertEqual(len(options), 12)
        self.assertTrue(options[0].default)
        report.inspect_candle._values = [options[-1].value]
        await report.inspect_candle.callback(i)
        payload = i.response.edit_message.call_args.kwargs
        old = payload["view"]
        historical = self.check_image(payload, "attachments")
        self.assertNotEqual(current.filename, historical.filename)
        self.assertEqual(old.focus, 0)
        self.assertTrue(old.inspect_candle.options[-1].default)
        self.assertIn(f"Mở {candles(old.q, 'DRAGON')[0].open}", historical.description)
        self.assertEqual(old.q, report.q)
        self.assertIn(str(quotes(old.q)["DRAGON"].price), old.embed.fields[-1].name)
        await old.portfolio.callback(i)
        payload = i.response.edit_message.call_args.kwargs
        self.assertEqual(payload["attachments"], [])
        self.assertIsNone(payload["embed"].image.url)
        await payload["view"].close_panel.callback(i)
        self.assertEqual(i.response.edit_message.call_args.kwargs["attachments"], [])

    async def test_fresh_file_per_user(self):
        a = Dashboard(self.cog.engine, 123, 1)
        b = Dashboard(self.cog.engine, 123, 2)
        _, first = await a.presentation(self.i)
        _, second = await b.presentation(self.i)
        self.addCleanup(first[0].close)
        self.addCleanup(second[0].close)
        self.assertIsNot(first[0].fp, second[0].fp)
        first[0].fp.read(100)
        self.assertEqual(second[0].fp.tell(), 0)

    async def test_missing_permissions_or_font(self):
        self.i.app_permissions.attach_files = False
        panel = Dashboard(self.cog.engine, 123, 456)
        embed, files = await panel.presentation(self.i)
        self.assertEqual(files, [])
        self.assertIn("Attach Files", embed.footer.text)
        self.assertTrue(all(code in embed.fields[-1].value for code in COMPANIES))
        self.i.app_permissions.attach_files = True
        panel = Dashboard(self.cog.engine, 123, 456, "reports", "CONTROL")
        with patch("cogs.market.chart_png", side_effect=OSError("missing font")):
            with self.assertLogs("cogs.market", level="ERROR"):
                embed, files = await panel.presentation(self.i)
        self.assertFalse(files)
        self.assertIn("CONTROL", embed.fields[-1].value)
        self.assertIsNone(embed.image.url)
