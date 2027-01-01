import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.market import Confirmation, Dashboard, MarketCog, PAGES, TradeForm
from fruit import Collection
from market import (CAPITAL, COMPANIES, CYCLE, Market, Order, TradeError, Transfer, candles,
                    VN, label, market_state, next_report, quarter, quotes)
from storage import Store


def interaction():
    i = MagicMock()
    i.guild_id, i.user.id = 7, 8
    i.id = 101
    i.client.store.rule.return_value = None
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.send_modal = AsyncMock()
    return i


class EconomyTests(unittest.TestCase):
    def test_reports(self):
        seen = set()
        for q in range(83000, 83000 + 10 * len(CYCLE)):
            state, pct, _ = market_state(q)
            seen.add(state.split()[0])
            if state.startswith("CRISIS"):
                self.assertLessEqual(pct, -10)
            for code in COMPANIES:
                self.assertGreater(quotes(q)[code].price, 0)
                bars = candles(q, code)
                self.assertEqual(len(bars), 12)
                self.assertEqual(bars[0].period, q-11)
                self.assertEqual(bars[-1].period, q)
                self.assertEqual(bars[-1].close, quotes(q)[code].price)
                for previous, bar in zip(bars, bars[1:]):
                    self.assertEqual(previous.close, bar.open)
                    self.assertGreater(bar.low, 0)
                    self.assertLessEqual(bar.low, min(bar.open, bar.close))
                    self.assertGreaterEqual(bar.high, max(bar.open, bar.close))
        self.assertTrue({"UP", "DOWN", "CRISIS"} <= seen)

    def test_vietnam_quarter_boundary(self):
        t = int(datetime(2026, 12, 30, 22, 45, tzinfo=VN).timestamp())
        self.assertEqual(next_report(83271), t)
        self.assertEqual(label(83271), "30/12 · 18:00")
        with patch("market.time.time", return_value=t-1):
            self.assertEqual(quarter(), 83271)
        with patch("market.time.time", return_value=t):
            self.assertEqual(quarter(), 83272)
        self.assertEqual(label(83272), "30/12 · 22:45")
        self.assertEqual(label(83277), "31/12 · 00:00")

    def test_fifteen_minute_intervals_across_midnight(self):
        start = int(datetime(2026, 12, 30, 23, 45, tzinfo=VN).timestamp())
        with patch("market.time.time", return_value=start) as clock:
            q = quarter()
            for k in range(96):
                clock.return_value = start + k * 900
                self.assertEqual(quarter(), q + k)
                self.assertEqual(next_report(quarter()), clock.return_value + 900)
                clock.return_value += 899
                self.assertEqual(quarter(), q + k)
            self.assertEqual(label(q+1), "31/12 · 00:00")

    def test_minute_cutover_and_midnight(self):
        start = int(datetime(2027, 1, 1, 9, 40, tzinfo=VN).timestamp())
        with patch("market.time.time", return_value=start - 1) as clock:
            old = quarter()
            self.assertEqual(label(old), "01/01 · 09:30")
            self.assertEqual(next_report(old), start)
            for k in range(1440):
                clock.return_value = start + k * 60
                self.assertEqual(quarter(), old + 1 + k)
                self.assertEqual(next_report(quarter()), clock.return_value + 60)
                clock.return_value += 59
                self.assertEqual(quarter(), old + 1 + k)
            self.assertEqual(label(old + 1 + 860), "02/01 · 00:00")


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.engine = Market(self.store.db)
        clock = patch("market.quarter", return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.engine.account(7, 8)

    def order(self, qty, side="buy", request=1, code="VENOM"):
        return Order(7, 8, code, side, qty, self.clock.return_value, request)

    def account(self):
        return self.engine.account(7, 8)

    def test_legacy_symbols_preserve_positions_and_history_on_restart(self):
        db = self.store.db
        expected = {}
        for i, (old, new) in enumerate([("MAY", "KITSUNE"), ("GIO", "DRAGON"),
                                        ("LUA", "VENOM"), ("HAI", "CONTROL")], 1):
            db.execute("INSERT INTO market_positions VALUES(7,8,?,?,?)", (old, i, 123*i))
            db.execute("INSERT INTO market_trades VALUES(?,7,8,?,'buy',?,123,100,456)", (i, old, i))
            expected[new] = (i, 123*i)
        db.commit()
        for _ in range(2):
            engine = Market(db)
            self.assertEqual(engine.read_account(7, 8).holdings, expected)
            self.assertEqual(engine.read_account(7, 8).cash, CAPITAL)
            self.assertEqual([tuple(r) for r in engine.history(7, 8)],
                             [("buy", s, expected[s][0], 123, 456) for s in reversed(expected)])
            self.assertEqual(engine.ranking(7, 100), [(8, self.account().equity(100))])

    def test_portfolio_cost_and_value_after_reports(self):
        first = self.order(20)
        self.engine.execute(first)
        self.assertEqual(self.account().equity(100), CAPITAL)
        self.clock.return_value = 101
        second = self.order(10, request=2)
        self.engine.execute(second)
        self.assertEqual(self.account().holdings["VENOM"], (30, first.total + second.total))
        self.engine.execute(self.order(15, "sell", 3))
        self.assertEqual(self.account().holdings["VENOM"], (15, (first.total + second.total + 1)//2))
        self.engine.execute(self.order(15, "sell", 4))
        self.assertFalse(self.account().holdings)
        self.assertEqual(self.account().cash, CAPITAL + (second.price - first.price) * 20)
        self.assertEqual(len(self.engine.history(7, 8)), 4)

    def test_no_unfunded_or_invalid_orders(self):
        for order in [self.order(-1), self.order(0), self.order(1.5), self.order(1, "sell"),
                      self.order(999999), self.order(1, code="INVALID"), self.order(5, side="bad")]:
            with self.assertRaises(TradeError):
                self.engine.execute(order)
        self.assertEqual(self.account().cash, CAPITAL)
        self.assertFalse(self.engine.history(7, 8))

    def test_duplicate_and_stale_orders(self):
        order = self.order(1)
        self.engine.execute(order)
        with self.assertRaisesRegex(TradeError, "ghi nhận"):
            self.engine.execute(order)
        pending = self.order(1, request=2)
        self.clock.return_value += 1
        with self.assertRaisesRegex(TradeError, "quý mới"):
            self.engine.execute(pending)
        self.assertEqual(self.account().cash, CAPITAL - order.total)

    def test_two_valid_previews_no_overspend(self):
        qty = CAPITAL // self.order(1).price
        first = self.order(qty)
        second = self.order(qty, request=2)
        self.engine.validate(first)
        self.engine.validate(second)
        self.engine.execute(first)
        with self.assertRaises(TradeError):
            self.engine.execute(second)
        with self.assertRaises(TradeError):
            self.engine.execute(self.order(qty+1, "sell", 3))
        self.assertEqual(self.account().holdings["VENOM"][0], qty)

    def test_stale_preview_even_when_still_affordable(self):
        snapshot = self.account()
        self.engine.execute(self.order(1, code="DRAGON"))
        with self.assertRaisesRegex(TradeError, "Danh mục đã thay đổi"):
            self.engine.execute(self.order(1, request=2), expected=snapshot)
        self.assertEqual(len(self.engine.history(7, 8)), 1)

    def test_rollback_when_journal_fails(self):
        self.store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON market_trades
                              BEGIN SELECT RAISE(ABORT,'journal failure'); END""")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.engine.execute(self.order(10))
        self.assertEqual(self.account().cash, CAPITAL)
        self.assertFalse(self.account().holdings)

    def test_separate_guilds_and_ranking(self):
        order = self.order(5)
        self.engine.execute(order)
        self.assertEqual(self.engine.account(19, 8).cash, CAPITAL)
        self.assertFalse(self.engine.account(7, 9).holdings)
        self.assertFalse(self.engine.history(19, 8))
        self.assertEqual(self.engine.ranking(19, 101), [(8, CAPITAL)])
        expected = CAPITAL + 5 * (quotes(101)["VENOM"].price - order.price)
        self.assertEqual(dict(self.engine.ranking(7, 101)), {8: expected, 9: CAPITAL})

    def test_restart_and_coexistence(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db.sqlite3"
            a = Store(path)
            a.set_rule(7, "poll", {"role:99"})
            engine = Market(a.db)
            engine.account(7, 8)
            order = self.order(5)
            engine.execute(order)
            a.close()
            b = Store(path)
            try:
                engine = Market(b.db)
                self.assertEqual(engine.account(7, 8).cash, CAPITAL - order.total)
                self.assertEqual(engine.account(7, 8).holdings["VENOM"][0], 5)
                self.assertEqual(len(engine.history(7, 8)), 1)
                self.assertEqual(b.rule(7, "poll"), {"role:99"})
            finally:
                b.close()


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.engine = Market(self.store.db)
        for uid in (8, 9):
            self.engine.account(7, uid)
        self.tx = Transfer(7, 8, 9, 5000, 1)

    def test_transfer_persists_without_changing_holdings(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "market.sqlite3"
            first = Store(db)
            try:
                engine = Market(first.db)
                engine.account(7, 8)
                engine.account(7, 9)
                with patch("market.quarter", return_value=100):
                    engine.execute(Order(7, 8, "DRAGON", "buy", 5, 100, 20))
                before = engine.account(7, 8)
                self.assertEqual(engine.transfer(self.tx, expected=before.cash), before.cash-5000)
            finally:
                first.close()
            second = Store(db)
            try:
                engine = Market(second.db)
                self.assertEqual(engine.ranking(7, 100), [(9, CAPITAL+5000), (8, CAPITAL-5000)])
                self.assertEqual(engine.account(7, 8).holdings, before.holdings)
                self.assertEqual(engine.net_transfers(7, 8), -5000)
                self.assertEqual(engine.net_transfers(7, 9), 5000)
                self.assertEqual(len(engine.transfers(7, 9)), 1)
                with self.assertRaisesRegex(TradeError, "ghi nhận"):
                    engine.transfer(self.tx, expected=before.cash)
            finally:
                second.close()

    def test_reject_invalid_or_cross_server(self):
        self.engine.account(19, 10)
        for uid, value in [(9, 0), (9, -1), (9, 1.5), (9, True), (9, CAPITAL+1), (8, 1), (10, 1)]:
            with self.subTest(uid=uid, value=value), self.assertRaises(TradeError):
                self.engine.transfer(Transfer(7, 8, uid, value, 2), expected=CAPITAL)
        with self.assertRaises(TradeError):
            self.engine.transfer(Transfer(7, 10, 9, 1, 3), expected=CAPITAL)
        self.assertEqual(self.engine.ranking(7, 100), [(8, CAPITAL), (9, CAPITAL)])
        self.assertEqual(self.engine.ranking(19, 100), [(10, CAPITAL)])
        self.assertFalse(self.engine.transfers(7, 8))

    def test_stale_preview_and_exact_balance(self):
        cash = self.engine.preview_transfer(self.tx)
        self.engine.transfer(Transfer(7, 8, 9, 1, 2), expected=cash)
        with self.assertRaisesRegex(TradeError, "đã thay đổi"):
            self.engine.transfer(self.tx, expected=cash)
        self.assertEqual(self.engine.transfer(Transfer(7, 8, 9, cash-1, 3), expected=cash-1), 0)
        self.assertEqual(self.engine.account(7, 9).cash, 2*CAPITAL)

    def test_rollback_both_balances_if_logging_fails(self):
        self.store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON market_transfers
                              BEGIN SELECT RAISE(ABORT,'journal failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.engine.transfer(self.tx, expected=CAPITAL)
        self.assertEqual(self.engine.ranking(7, 100), [(8, CAPITAL), (9, CAPITAL)])
        self.assertFalse(self.engine.transfers(7, 8))


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.cog = MarketCog(store)
        self.engine = self.cog.engine

    async def payment(self, value=None):
        i = interaction()
        i.guild.id = 7
        i.guild.fetch_member = AsyncMock()
        i.response.defer = AsyncMock()
        i.edit_original_response = AsyncMock()
        target = SimpleNamespace(id=9, guild=i.guild, display_name="Minh", bot=False)
        self.engine.account(7, 8)
        self.engine.account(7, 9)
        await self.cog.market.get_command("pay").callback(self.cog, i, target, value)
        return i

    async def test_pay_modal_and_confirm_once(self):
        i = await self.payment()
        form = i.response.send_modal.call_args.args[0]
        form.value_input._value = "5000"
        await form.on_submit(i)
        data = i.response.send_message.call_args.kwargs
        self.assertTrue(data["ephemeral"])
        self.assertIn("<@9>", data["embed"].description)
        self.assertIn("5.000 token", data["embed"].description)
        self.assertEqual(data["embed"].fields[0].name, "Số dư token sau khi chuyển")
        preview = data["view"]
        self.assertEqual(self.engine.account(7, 8).cash, CAPITAL)
        self.assertTrue(await preview.interaction_check(i))
        await preview.confirm.callback(i)
        await preview.confirm.callback(i)
        i.guild.fetch_member.assert_awaited_once_with(9)
        self.assertIn("95.000 token", i.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.engine.account(7, 8).cash, CAPITAL-5000)
        self.assertEqual(self.engine.account(7, 9).cash, CAPITAL+5000)
        self.assertIsNone(i.edit_original_response.call_args.kwargs["view"])
        for uid in (8, 9):
            history = Dashboard(self.engine, 7, uid, "history").embed
            self.assertIn("5.000", history.fields[1].value)
            portfolio = Dashboard(self.engine, 7, uid, "portfolio").embed
            self.assertIn("**+0 token**", portfolio.fields[1].value)

    async def test_pay_cancel_and_permissions(self):
        i = await self.payment(50)
        preview = i.response.send_message.call_args.kwargs["view"]
        i.user.id = 9
        self.assertFalse(await preview.interaction_check(i))
        i.user.id = 8
        i.client.store.rule.return_value = set()
        self.assertFalse(await preview.interaction_check(i))
        i.client.store.rule.return_value = None
        await preview.cancel.callback(i)
        await preview.confirm.callback(i)
        self.assertFalse(self.engine.transfers(7, 8))

    async def test_pay_recipient_left(self):
        i = await self.payment(50)
        preview = i.response.send_message.call_args.kwargs["view"]
        i.guild.fetch_member.side_effect = discord.NotFound(SimpleNamespace(status=404, reason="Gone"), "Gone")
        await preview.confirm.callback(i)
        self.assertIn("rời server", i.edit_original_response.call_args.kwargs["content"])
        self.assertFalse(self.engine.transfers(7, 8))

    async def test_pay_invalid_target_and_input(self):
        i = interaction()
        for uid, bot, guild in [(9, True, 7), (8, False, 7), (9, False, 19)]:
            target = SimpleNamespace(id=uid, bot=bot, guild=SimpleNamespace(id=guild))
            await self.cog.market.get_command("pay").callback(self.cog, i, target)
        i.response.send_modal.assert_not_called()
        self.assertEqual(i.response.send_message.await_count, 3)
        i = await self.payment()
        form = i.response.send_modal.call_args.args[0]
        form.value_input._value = "-500"
        await form.on_submit(i)
        self.assertNotIn("view", i.response.send_message.call_args.kwargs)

    async def test_profile_private_without_automatic_enrollment(self):
        i = interaction()
        await self.cog.market.get_command("profile").callback(self.cog, i)
        reply = i.response.send_message.call_args
        self.assertTrue(reply.kwargs["ephemeral"])
        self.assertIn("/market menu", reply.args[0])
        self.assertEqual(self.engine.ranking(7, 100), [])

    async def test_profile_all_companies_after_buys_and_sales(self):
        i = interaction()
        i.user.display_name = "Minh"
        i.user.display_avatar.url = "https://example.org/avatar.png"
        profile = self.cog.market.get_command("profile")
        for guild, user in [(7, 8), (7, 9), (19, 8)]:
            self.engine.account(guild, user)
        with patch("market.quarter", return_value=100), patch("cogs.market.quarter", return_value=100):
            for request, (guild, user, code, side, qty) in enumerate([
                (7, 8, "KITSUNE", "buy", 12), (7, 8, "KITSUNE", "sell", 5),
                (7, 8, "DRAGON", "buy", 4), (7, 8, "VENOM", "buy", 3),
                (7, 8, "VENOM", "sell", 3), (7, 9, "CONTROL", "buy", 1),
                (19, 8, "CONTROL", "buy", 2),
            ], 1):
                self.engine.execute(Order(guild, user, code, side, qty, 100, request))
            before = self.engine.db.total_changes
            await profile.callback(self.cog, i)
            self.assertEqual(self.engine.db.total_changes, before)
        reply = i.response.send_message.call_args.kwargs
        self.assertTrue(reply["ephemeral"])
        embed = reply["embed"]
        self.assertEqual(embed.author.name, "Minh")
        self.assertIn("#1", embed.description)
        fields = {f.name: f.value for f in embed.fields}
        rows = fields["Số lượng và giá trị theo công ty"].splitlines()
        self.assertEqual(len(rows), len(COMPANIES))
        for code, qty in {"KITSUNE": 7, "DRAGON": 4, "VENOM": 0, "CONTROL": 0}.items():
            row = next(line for line in rows if code in line)
            self.assertIn(COMPANIES[code].industry, row)
            self.assertIn(f"**{qty} cổ phiếu**", row)
            value = qty * quotes(100)[code].price
            self.assertIn(f"{value:,} token".replace(",", "."), row)
        self.assertIn("100.000", fields["Tổng tài sản"])

    async def test_profile_transfers_affect_rank_but_not_profit(self):
        i = interaction()
        for uid in (8, 9, 10):
            self.engine.account(7, uid)
        self.engine.transfer(Transfer(7, 8, 9, 5000, 1), expected=CAPITAL)
        await self.cog.market.get_command("profile").callback(self.cog, i)
        embed = i.response.send_message.call_args.kwargs["embed"]
        self.assertIn("#3", embed.description)
        fields = {f.name: f.value for f in embed.fields}
        self.assertEqual(fields["token"], "95.000")
        self.assertIn("+0 token", fields["Lãi/lỗ đầu tư"])
        self.assertEqual(fields["Token nhận trừ token chuyển"], "-5.000")

    async def test_profile_and_portfolio_exclude_fruit_chest_spend_from_profit(self):
        i = interaction()
        self.engine.account(7, 8)
        Collection(self.engine.db).roll(7, 8, 99)
        await self.cog.market.get_command("profile").callback(self.cog, i)
        embed = i.response.send_message.call_args.kwargs["embed"]
        fields = {f.name: f.value for f in embed.fields}
        self.assertEqual(fields["token"], "50.000")
        self.assertEqual(fields["Tổng tài sản"], "**50.000**")
        self.assertIn("+0 token", fields["Lãi/lỗ đầu tư"])
        portfolio = Dashboard(self.engine, 7, 8, "portfolio").embed
        self.assertIn("**+0 token**", portfolio.fields[1].value)

    async def test_top_read_only_ties_and_own_rank(self):
        i = interaction()
        top = self.cog.market.get_command("top")
        await top.callback(self.cog, i)
        self.assertFalse(self.engine.ranking(7, 100))
        for uid in range(1, 13):
            self.engine.account(7, uid)
        self.engine.transfer(Transfer(7, 8, 9, 5000, 1), expected=CAPITAL)
        await top.callback(self.cog, i)
        data = i.response.send_message.call_args.kwargs
        self.assertTrue(data["ephemeral"])
        rows = data["embed"].fields[0].value.splitlines()
        self.assertEqual(len(rows), 11)
        self.assertIn("<@9>", rows[0])
        self.assertIn("#02", rows[9])
        self.assertIn("#12", rows[10])
        self.assertIn("← bạn", rows[10])

    async def test_help_lists_commands_without_creating_account(self):
        i = interaction()
        group = self.cog.market
        await group.get_command("help").callback(self.cog, i)
        reply = i.response.send_message.call_args.kwargs
        self.assertTrue(reply["ephemeral"])
        guide = reply["embed"]
        self.assertIn("1 phút", guide.fields[-1].value)
        self.assertTrue(all(code in guide.fields[-2].value for code in COMPANIES))
        for cmd in group.commands:
            self.assertIn(f"/market {cmd.name}", guide.fields[0].value)
        for page in PAGES.values():
            self.assertIn(page, guide.fields[1].value)
        self.assertTrue(all(len(f.value) <= 1024 for f in guide.fields))
        self.assertFalse(self.engine.ranking(i.guild_id, quarter()))
        view = reply["view"]
        i.client.store.rule.return_value = set()
        self.assertFalse(await view.interaction_check(i))
        i.client.store.rule.return_value = None
        self.assertTrue(await view.interaction_check(i))
        await view.open_game.callback(i)
        board = i.response.edit_message.call_args.kwargs["view"]
        self.assertIsInstance(board, Dashboard)
        i.client.tree.get_command.return_value = group
        await board.guide.callback(i)
        self.assertTrue(i.response.send_message.call_args.kwargs["ephemeral"])
        self.assertFalse(board.is_finished())

    async def test_menu_and_permissions(self):
        i = interaction()
        await self.cog.market.get_command("menu").callback(self.cog, i)
        data = i.response.send_message.call_args.kwargs
        self.assertTrue(data["ephemeral"])
        self.assertTrue(data["view"].sell.disabled)
        for page in PAGES:
            panel = Dashboard(self.engine, 7, 8, page)
            self.assertTrue(await panel.interaction_check(i))
            self.assertLessEqual(len(panel.embed), 6000)
            self.assertTrue(all(len(f.value) <= 1024 for f in panel.embed.fields))
            self.assertEqual(len(panel.company.options), 4)
            self.assertLessEqual(len(panel.to_components()), 5)
        i.user.id = 20
        self.assertFalse(await panel.interaction_check(i))
        i.user.id = 8
        i.client.store.rule.return_value = set()
        self.assertFalse(await panel.interaction_check(i))

    async def test_preview_confirm_and_cancel(self):
        i = interaction()
        panel = Dashboard(self.engine, 7, 8)
        await panel.buy.callback(i)
        form = i.response.send_modal.call_args.args[0]
        self.assertIsInstance(form, TradeForm)
        form.quantity._value = "5"
        await form.on_submit(i)
        preview = i.response.edit_message.call_args.kwargs["view"]
        self.assertEqual(i.response.edit_message.call_args.kwargs["attachments"], [])
        self.assertIsInstance(preview, Confirmation)
        self.assertEqual(self.engine.account(7, 8).cash, CAPITAL)
        await preview.confirm.callback(i)
        updated = i.response.edit_message.call_args.kwargs["view"]
        self.assertFalse(updated.sell.disabled)
        self.assertEqual(self.engine.account(7, 8).holdings["KITSUNE"][0], 5)
        await updated.sell.callback(i)
        form = i.response.send_modal.call_args.args[0]
        form.quantity._value = "3"
        await form.on_submit(i)
        preview = i.response.edit_message.call_args.kwargs["view"]
        await preview.cancel.callback(i)
        self.assertEqual(self.engine.account(7, 8).holdings["KITSUNE"][0], 5)

    async def test_revoke_access_while_typing(self):
        i = interaction()
        panel = Dashboard(self.engine, 7, 8)
        form = TradeForm(panel, "buy")
        form.quantity._value = "1"
        i.client.store.rule.return_value = set()
        await form.on_submit(i)
        i.response.edit_message.assert_not_awaited()
        self.assertFalse(self.engine.history(7, 8))
