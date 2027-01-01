import asyncio
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image

import fruit_art
from cogs.fruit import FruitCog
from fruit import (CATALOG, NEXT_TIER, POOLS, ROLL_COST, TIERS, TIER_WEIGHTS,
                   UNLIMITED_ROLL_USERS, Collection, DAY, parse_items, rate, tier_rate,
                   weighted_choice)
from market import Market, TradeError
from storage import Store


class ProbabilityTests(unittest.TestCase):
    def test_rates_and_ticket_boundaries(self):
        self.assertEqual([tier_rate(t) for t in TIERS], [.55, .25, .12, .065, .015])
        self.assertEqual([sum(pool.values()) for pool in POOLS.values()], [8500, 5400, 3000, 5250, 1173])
        self.assertEqual(CATALOG["Magnet"].weight, CATALOG["Spirit"].weight)
        self.assertEqual(CATALOG["Eagle"].weight, 1000)
        self.assertAlmostEqual(sum(rate(n) for n in CATALOG), 1)
        for tier, pool in POOLS.items():
            self.assertAlmostEqual(sum(rate(n) for n in pool), tier_rate(tier))
            self.assertAlmostEqual(sum(rate(n, within_tier=True) for n in pool), 1)
        for pool in [TIER_WEIGHTS, *POOLS.values()]:
            start = 0
            for name, weight in pool.items():
                for ticket in (start, start + weight - 1):
                    with patch("fruit.secrets.randbelow", return_value=ticket) as rng:
                        self.assertEqual(weighted_choice(pool), name)
                        rng.assert_called_once_with(sum(pool.values()))
                start += weight


class CollectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"db.sqlite3"
        self.setup_db()

    def setup_db(self):
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.db = Collection(self.store.db)

    def seed(self, uid, items):
        with self.store.db:
            self.db._credit(1, uid, items)

    def seed_cash(self, uid, cash=10_000_000, guild=1):
        with self.store.db:
            self.store.db.execute("INSERT OR REPLACE INTO market_accounts VALUES(?,?,?)", (guild, uid, cash))

    def test_all_44_reachable_persistent_and_isolated(self):
        self.seed_cash(11, len(CATALOG) * ROLL_COST)
        tier_start = 0
        request = 0
        for tier, pool in POOLS.items():
            start = 0
            for name, weight in pool.items():
                request += 1
                now = 1_800_000_000 + ((request - 1) // 5) * DAY
                with patch("fruit.time.time", return_value=now), patch(
                        "fruit.secrets.randbelow", side_effect=[tier_start, start]):
                    self.assertEqual(self.db.roll(1, 11, request), name)
                start += weight
            tier_start += TIER_WEIGHTS[tier]
        self.assertEqual(self.db.cash(1, 11), 0)
        self.store.close()
        self.setup_db()
        with self.assertRaises(TradeError):
            self.db.roll(1, 11, request)
        self.assertEqual(self.db.inventory(1, 11), {n:[1, 0] for n in CATALOG})
        self.assertFalse(self.db.inventory(2, 11))
        self.assertFalse(self.db.inventory(1, 12))

    def test_cooldown_starts_on_fifth_roll_and_repeats(self):
        self.seed_cash(11, 10 * ROLL_COST)
        first = 1_800_000_000
        fifth = first + 7200
        for request, ts in enumerate((first, first + 1800, first + 3600, first + 5400, fifth), 1):
            with patch("fruit.time.time", return_value=ts):
                self.db.roll(1, 11, request)
                self.assertEqual(self.db.roll_status(1, 11).remaining, 5 - request)
        self.store.close()
        self.setup_db()
        with patch("fruit.time.time", return_value=fifth + DAY - 1):
            self.assertEqual(self.db.roll_status(1, 11).reset_at, fifth + DAY)
            self.assertEqual(self.db.roll_status(2, 11).remaining, 5)
            self.assertEqual(self.db.roll_status(1, 12).remaining, 5)
            with self.assertRaisesRegex(TradeError, str(fifth + DAY)):
                self.db.roll(1, 11, 6)
            self.assertEqual(sum(x[0] for x in self.db.inventory(1, 11).values()), 5)
        with patch("fruit.time.time", return_value=fifth + DAY):
            self.assertEqual(self.db.roll_status(1, 11).remaining, 5)
            for request in (6, 7, 8, 9, 10):
                self.db.roll(1, 11, request)
            self.assertEqual(self.db.roll_status(1, 11).reset_at, fifth + 2 * DAY)
            with self.assertRaises(TradeError):
                self.db.roll(1, 11, 11)

    def test_last_roll_shared_across_connections_and_failed_rolls_do_not_count(self):
        self.seed_cash(11, 6 * ROLL_COST)
        for req in (1, 2, 3):
            self.db.roll(1, 11, req)
        with self.assertRaises(TradeError):
            self.db.roll(1, 11, 1)
        self.assertEqual(self.db.cash(1, 11), 3 * ROLL_COST)
        self.seed(11, {"Rocket": 8})
        self.db.upgrade(1, 11, {"Rocket": 8}, 4)
        self.db.roll(1, 11, 5)
        with patch.object(self.db, "_credit", side_effect=sqlite3.IntegrityError):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.roll(1, 11, 6)
        self.assertEqual(self.db.cash(1, 11), 2 * ROLL_COST)
        other = Store(self.path)
        self.addCleanup(other.close)
        second = Collection(other.db)
        self.assertEqual(second.roll_status(1, 11).remaining, 1)
        self.db.roll(1, 11, 6)
        with self.assertRaises(TradeError):
            second.roll(1, 11, 7)
        self.assertEqual(second.roll_status(1, 11).remaining, 0)
        self.assertEqual(second.cash(1, 11), ROLL_COST)

    def test_market_sync_and_insufficient_tokens(self):
        market = Market(self.store.db)
        with self.assertRaisesRegex(TradeError, "/market menu"):
            self.db.roll(1, 11, 1)
        market.account(1, 11)
        self.db.roll(1, 11, 1)
        self.assertEqual(market.read_account(1, 11).cash, 50_000)
        self.assertEqual(market.fruit_flow(1, 11), -50_000)
        self.seed_cash(11, 20_000)
        with self.assertRaises(TradeError) as ctx:
            self.db.roll(1, 11, 2)
        self.assertIn("50.000 token", str(ctx.exception))
        self.assertIn("bạn còn thiếu 30.000 token", str(ctx.exception))
        self.assertEqual(market.read_account(1, 11).cash, 20_000)

    def test_unlimited_roll_user_bypasses_daily_limit_but_still_pays(self):
        uid = next(iter(UNLIMITED_ROLL_USERS))
        self.seed_cash(uid, 5 * ROLL_COST)
        with patch("fruit.time.time", return_value=1_800_000_000):
            for req in range(1, 6):
                self.db.roll(1, uid, req)
                status = self.db.roll_status(1, uid)
                self.assertTrue(status.can_roll)
                self.assertIsNone(status.remaining)
        self.assertEqual(self.db.cash(1, uid), 0)
        with self.assertRaisesRegex(TradeError, "50.000 token"):
            self.db.roll(1, uid, 6)

    def test_adjusted_tier_weights_boosts_repeated_fruit_tier_within_last_10_rolls(self):
        uid = next(iter(UNLIMITED_ROLL_USERS))
        self.seed_cash(uid, 20 * ROLL_COST)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)
        for req in range(1, 4):
            with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]):
                self.db.roll(1, uid, req)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)
        with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]):
            self.db.roll(1, uid, 4)
        boosted = self.db.adjusted_tier_weights(1, uid)
        self.assertEqual(boosted["Uncommon"], TIER_WEIGHTS["Uncommon"] + TIER_WEIGHTS["Uncommon"] // 2)
        self.assertEqual(boosted["Common"], TIER_WEIGHTS["Common"])
        with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]) as choice:
            self.db.roll(1, uid, 5)
            self.assertEqual(choice.call_args_list[0].args[0], boosted)
        boosted5 = self.db.adjusted_tier_weights(1, uid)
        self.assertEqual(boosted5["Uncommon"], TIER_WEIGHTS["Uncommon"] * 2)
        distinct = [n for n in CATALOG if n != "Ice"][:10]
        for idx, name in enumerate(distinct, 6):
            tier = CATALOG[name].tier
            with patch("fruit.weighted_choice", side_effect=[tier, name]):
                self.db.roll(1, uid, idx)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)
        self.assertEqual(market.fruit_flow(1, 11), -50_000)
        self.assertEqual(self.db.roll_status(1, 11).remaining, 2)
        self.seed(11, {"Rocket": 9})
        self.seed(12, {"Spin": 1})
        self.db.upgrade(1, 11, {"Rocket": 8}, 3)
        self.db.post(1, 11, {"Rocket": 1}, 4, want={"Spin": 1})
        self.db.settle(1, 12, self.db.offers(1)[0], 5)
        self.assertEqual(market.read_account(1, 11).cash, 20_000)

    def test_unlimited_roll_user_bypasses_daily_limit_but_still_pays(self):
        uid = next(iter(UNLIMITED_ROLL_USERS))
        self.seed_cash(uid, 5 * ROLL_COST)
        with patch("fruit.time.time", return_value=1_800_000_000):
            for req in range(1, 6):
                self.db.roll(1, uid, req)
                status = self.db.roll_status(1, uid)
                self.assertTrue(status.can_roll)
                self.assertIsNone(status.remaining)
        self.assertEqual(self.db.cash(1, uid), 0)
        with self.assertRaisesRegex(TradeError, "50.000 token"):
            self.db.roll(1, uid, 6)

    def test_adjusted_tier_weights_boosts_repeated_fruit_tier_within_last_10_rolls(self):
        uid = next(iter(UNLIMITED_ROLL_USERS))
        self.seed_cash(uid, 20 * ROLL_COST)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)
        for req in range(1, 4):
            with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]):
                self.db.roll(1, uid, req)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)
        with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]):
            self.db.roll(1, uid, 4)
        boosted = self.db.adjusted_tier_weights(1, uid)
        self.assertEqual(boosted["Uncommon"], TIER_WEIGHTS["Uncommon"] + TIER_WEIGHTS["Uncommon"] // 2)
        self.assertEqual(boosted["Common"], TIER_WEIGHTS["Common"])
        with patch("fruit.weighted_choice", side_effect=["Uncommon", "Ice"]) as choice:
            self.db.roll(1, uid, 5)
            self.assertEqual(choice.call_args_list[0].args[0], boosted)
        boosted5 = self.db.adjusted_tier_weights(1, uid)
        self.assertEqual(boosted5["Uncommon"], TIER_WEIGHTS["Uncommon"] * 2)
        distinct = [n for n in CATALOG if n != "Ice"][:10]
        for idx, name in enumerate(distinct, 6):
            tier = CATALOG[name].tier
            with patch("fruit.weighted_choice", side_effect=[tier, name]):
                self.db.roll(1, uid, idx)
        self.assertEqual(self.db.adjusted_tier_weights(1, uid), TIER_WEIGHTS)

    def test_legacy_sale_released_and_trade_preserved(self):
        self.seed(11, {"Rocket": 2})
        with self.store.db:
            self.store.db.execute("""INSERT INTO fruit_offers VALUES
                (1,1,11,'{"Rocket":1}','{}',500,4102444800,'open',NULL)""")
        self.db.post(1, 11, {"Rocket": 1}, 2, want={"Spin": 1})
        self.store.close()
        self.setup_db()
        self.assertEqual(self.store.db.execute("SELECT status FROM fruit_offers WHERE id=1").fetchone()[0],
                         "cancelled")
        self.assertEqual(self.db.inventory(1, 11), {"Rocket":[2, 1]})
        self.assertEqual([o.id for o in self.db.offers(1)], [2])

    def test_trade_expiry_during_downtime(self):
        with patch("fruit.time.time", return_value=500):
            self.seed(11, {"Rocket": 1})
            self.db.post(1, 11, {"Rocket": 1}, 2, want={"Spin": 1})
            offer, = self.db.offers(1)
        self.store.close()
        self.setup_db()
        with patch("fruit.time.time", return_value=500+DAY-1):
            self.assertEqual(self.db.inventory(1, 11)["Rocket"], [1, 1])
            with self.assertRaises(TradeError):
                self.db.post(1, 11, {"Rocket": 1}, 3, want={"Spin": 1})
        with patch("fruit.time.time", return_value=500+DAY):
            self.assertEqual(self.db.inventory(1, 11)["Rocket"], [1, 0])
            self.assertFalse(self.db.offers(1))
            with self.assertRaises(TradeError):
                self.db.settle(1, 12, offer, 4)

    def test_trade_limit_and_multiple_items(self):
        for a,b in [("Blade","Rocket"), ("Rocket","Blade"), ("Blade","Blade")]:
            with self.assertRaises(TradeError):
                self.db.validate_trade({a:1}, {b:1})
        self.seed(11, {"Blade":1, "Spin":2})
        self.db.post(1, 11, {"Blade":1, "Spin":2}, 2, want={"Spring":1})
        offer, = self.db.offers(1)
        for guild, user, cancel in [(1,11,False), (1,12,True), (2,12,False), (1,12,False)]:
            with self.assertRaises(TradeError):
                self.db.settle(guild, user, offer, 3, cancel=cancel)
        self.seed(12, {"Spring":1})
        with self.assertRaises(TradeError):
            self.db.settle(1, 12, replace(offer, want={}), 3)
        self.store.db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON fruit_inventory
                              WHEN NEW.user=12 BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.settle(1, 12, offer, 3)
        self.assertEqual(self.db.offers(1), [offer])
        self.assertEqual(self.db.inventory(1, 11)["Spin"], [2,2])
        self.store.db.execute("DROP TRIGGER reject")
        self.db.settle(1, 12, offer, 3)
        second = Store(self.path)
        self.addCleanup(second.close)
        with self.assertRaises(TradeError):
            Collection(second.db).settle(1, 13, offer, 4)
        self.assertEqual(self.db.inventory(1, 12), {"Blade":[1,0], "Spin":[2,0]})
        self.assertEqual(self.db.inventory(1, 11), {"Spring":[1,0]})

    def test_top_distinct_and_input(self):
        self.assertEqual(parse_items("rocket*2, Dragon_east"), {"Rocket":2,"Dragon East":1})
        for text in ("", "Spin*0", "Spin*-1", "fake", "Spin,Spin", "Blade*1.0", "Ice*9999999"):
            with self.assertRaises(TradeError):
                parse_items(text)
        self.seed(11, {n:2 for n in CATALOG})
        self.assertEqual(list(self.db.top(1,11)),
                         ["Dragon East", "Dragon North", "Dragon West", "Control", "Kitsune"])

    def test_trade_points_and_limit(self):
        db = Collection(self.store.db)
        self.assertEqual(db.value({"Magnet":1}), 6000000)
        self.assertEqual(db.value({"Eagle":1}), 550000)
        self.assertEqual(db.value({"Dragon East":1, "Dragon West":1, "Dragon North":1}), 45000000)
        self.assertTrue(all(f.score > 0 for f in CATALOG.values()))
        db.validate_trade({"Venom":1}, {"Control":1})
        with self.assertRaises(TradeError):
            db.validate_trade({"Magnet":1}, {"Control":1, "Rocket":1})


    def test_upgrade_each_tier_and_every_possible_result(self):
        request = 0
        for tier, higher in NEXT_TIER.items():
            ingredient = next(iter(POOLS[tier]))
            start = 0
            for name, weight in POOLS[higher].items():
                request += 1
                self.seed(request, {ingredient:8})
                with patch("fruit.secrets.randbelow", return_value=start) as rng:
                    self.assertEqual(self.db.upgrade(1, request, {ingredient:8}, request), name)
                    rng.assert_called_once_with(sum(POOLS[higher].values()))
                self.assertEqual(self.db.inventory(1, request), {name:[1,0]})
                start += weight
        self.store.close()
        self.setup_db()
        self.assertEqual(self.db.inventory(1, request), {name:[1,0]})

    def test_upgrade_rechecks_materials_and_rolls_back(self):
        parts = {"Spin":3, "Rocket":5}
        self.seed(11, parts)
        self.assertEqual(self.db.check_upgrade(1, 11, parts), "Uncommon")
        self.db.post(1, 11, {"Spin":1}, 2, want={"Rocket":1})
        self.assertEqual(self.db.materials(1,11)["Common"], {"Spin":2,"Rocket":5})
        with self.assertRaises(TradeError):
            self.db.upgrade(1, 11, parts, 3)
        self.db.settle(1, 11, self.db.offers(1)[0], 12, cancel=True)
        self.store.db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON fruit_inventory
                         WHEN NEW.qty>OLD.qty BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.upgrade(1, 11, parts, 4)
        self.assertEqual(self.db.materials(1,11)["Common"], parts)
        self.store.db.execute("DROP TRIGGER reject")
        result = self.db.upgrade(1, 11, parts, 4)
        self.assertEqual(self.db.inventory(1, 11), {result:[1,0]})

    def test_invalid_upgrades_and_duplicate_confirmation(self):
        self.seed(11, {"Rocket":16, "Ice":4, "Magnet":8})
        for parts in ({"Rocket":7}, {"Rocket":9}, {"Magnet":8}, {"unknown":8},
                      {"Rocket":4,"Ice":4}, {"Rocket":9,"Blade":-1}, {"Rocket":8.0}):
            with self.assertRaises(TradeError):
                self.db.upgrade(1, 11, parts, 1)
        for g,u in [(2,11),(1,12)]:
            with self.assertRaises(TradeError):
                self.db.upgrade(g, u, {"Rocket":8}, 1)
        self.db.upgrade(1, 11, {"Rocket":8}, 1)
        with self.assertRaises(TradeError):
            self.db.upgrade(1, 11, {"Rocket":8}, 1)
        self.assertEqual(self.db.inventory(1, 11)["Rocket"], [8,0])

    def test_eight_distinct_legendary_materials(self):
        parts = parse_items("Spider, Quake, Sound, Love, Pain, Creation, Portal, Phoenix", limit=8)
        self.seed(11, parts)
        result = self.db.upgrade(1, 11, parts, 9)
        self.assertEqual(CATALOG[result].tier, "Mythical")
        self.assertEqual(self.db.inventory(1, 11), {result:[1,0]})


class MenuTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.cog = FruitCog(store)
        self.i = i = MagicMock(guild_id=7,id=7)
        i.user.id = 8
        i.app_permissions.attach_files = False
        i.client.store.rule.return_value = None
        i.response.is_done.return_value = False
        i.response.defer = AsyncMock()
        i.response.send_message = AsyncMock()
        i.response.send_modal = AsyncMock()
        i.edit_original_response = AsyncMock()

    def view(self):
        return self.i.edit_original_response.call_args.kwargs["view"]

    async def test_fallback_and_access(self):
        for cmd in ("bloxfruit","storage","trade","show","upgrade"):
            await self.cog.open(self.i,cmd,fresh=True)
            if cmd == "show":
                self.assertIsNone(self.view())
                continue
            view = self.view()
            self.assertLessEqual(len(view.to_components()),5)
            self.i.user.id = 10
            self.assertFalse(await view.interaction_check(self.i))
            self.i.user.id = 8
        self.assertFalse(self.cog.db.inventory(7,8))

    async def test_permission_revocation_and_images(self):
        i = self.i
        i.app_permissions.attach_files = True
        await self.cog.open(i, "bloxfruit", fresh=True)
        view = self.view()
        msg = i.edit_original_response.call_args.kwargs
        self.assertEqual(msg["attachments"][0].filename, "common-chest.png")
        self.assertEqual(msg["embed"].image.url, "attachment://common-chest.png")
        self.assertTrue(await view.interaction_check(i))
        i.user.roles = []
        i.client.store.rule.return_value = set()
        self.assertFalse(await view.interaction_check(i))

    async def test_read_only_catalog_and_player_listing(self):
        i = self.i
        await self.cog.open(i,"bloxfruit",fresh=True)
        for tier in TIERS:
            await self.view().catalog(i,tier)
            self.assertFalse(any(m.row==1 for m in self.view().children))
        await self.cog.open(i,"bloxfruit",fresh=True)
        self.assertFalse(self.cog.db.inventory(7,8))
        self.assertFalse(any("Mua" in str(getattr(b, "label", "")) for b in self.view().children))
        with self.cog.db.db:
            self.cog.db._credit(7,8,{"Blade":1})
        await self.cog.open(i,"trade")
        await next(b for b in self.view().children if b.label=="Tạo đề nghị").callback(i)
        form = i.response.send_modal.call_args.args[0]
        form.give._value, form.want._value = "Blade", "Rocket*6"
        i.id=8
        await form.on_submit(i)
        await self.view().children[0].callback(i)
        self.assertEqual(self.cog.db.inventory(7,8)["Blade"], [1,1])

    async def test_upgrade_modal_confirm_and_alias_permissions(self):
        from cogs.access import allowed
        i = self.i
        i.user.roles = []
        i.client.store.rule.return_value = set()
        self.assertFalse(allowed(i,"upgarde"))
        i.client.store.rule.assert_called_with(7,"upgrade")
        i.client.store.rule.return_value = None
        with self.cog.db.db:
            self.cog.db._credit(7,8,{"Rocket":5,"Spin":4,"Blade":2})
        await self.cog.upgrade_alias.callback(self.cog, i)
        menu = self.view().children[0]
        self.assertEqual([o.value for o in menu.options], ["Common"])
        menu._values = ["Common"]
        await menu.callback(i)
        self.assertEqual(self.view().children[0].label, "Chọn nguyên liệu")
        await self.view().children[0].callback(i)
        form = i.response.send_modal.call_args.args[0]
        self.assertEqual(form.ingredients.default,"Rocket*5, Spin*3")
        form.ingredients._value = "Rocket*4, Spin*4"
        await form.on_submit(i)
        self.assertEqual(self.cog.db.inventory(7,8)["Rocket"][0],5)
        with patch("fruit.secrets.randbelow", return_value=0):
            await self.view().children[0].callback(i)
        self.assertEqual(self.cog.db.inventory(7,8),{"Rocket":[1,0],"Blade":[2,0],"Dark":[1,0]})
        self.assertIn("Dark", i.edit_original_response.call_args.kwargs["embed"].description)

    async def test_roll_animation_and_reveal(self):
        i = self.i
        Market(self.cog.db.db).account(7, 8)
        i.app_permissions.attach_files = True
        i.response.is_done.return_value = True
        with patch("cogs.fruit.asyncio.sleep", new_callable=AsyncMock) as wait:
            await self.cog.common.callback(self.cog, i)
            wait.assert_awaited_once_with(5)
        opening, result = i.edit_original_response.await_args_list
        self.assertEqual(opening.kwargs["attachments"][0].filename, "common.gif")
        self.assertEqual(result.kwargs["attachments"][0].filename, "fruit.png")
        name, = self.cog.db.inventory(7, 8)
        self.assertIn(name, result.kwargs["embed"].title)
        value = f"{CATALOG[name].score:,} token".replace(",", ".")
        self.assertIn(value, result.kwargs["embed"].description)
        self.assertIn("50.000 token", result.kwargs["embed"].description)
        self.assertEqual(self.cog.db.cash(7, 8), 50_000)
        i.app_permissions.attach_files = False
        for cmd in ("storage", "show"):
            await self.cog.open(i, cmd)
            self.assertIn(value, i.edit_original_response.call_args.kwargs["embed"].description)
        self.assertFalse(self.cog.rolling)

    async def test_roll_requires_wallet_and_reports_shortfall(self):
        i = self.i
        await self.cog.common.callback(self.cog, i)
        self.assertIn("/market menu", i.edit_original_response.call_args.kwargs["content"])
        with self.cog.db.db:
            self.cog.db.db.execute("INSERT INTO market_accounts VALUES(7, 8, 12500)")
        i.id = 9
        await self.cog.common.callback(self.cog, i)
        msg = i.edit_original_response.call_args.kwargs["content"]
        self.assertIn("50.000 token", msg)
        self.assertIn("bạn còn thiếu 37.500 token", msg)
        self.assertFalse(self.cog.db.inventory(7, 8))

    async def test_common_button_and_command_share_limit(self):
        i = self.i
        with self.cog.db.db:
            self.cog.db.db.execute("INSERT INTO market_accounts VALUES(7, 8, 300000)")
        for req in (1, 2, 3, 4):
            self.cog.db.roll(7, 8, req)
        await self.cog.open(i, "bloxfruit", fresh=True)
        self.assertIn("1/5", i.edit_original_response.call_args.kwargs["embed"].description)
        button = self.view().children[0]
        self.assertFalse(button.disabled)
        i.response.is_done.return_value = True
        with patch("cogs.fruit.asyncio.sleep", new_callable=AsyncMock) as wait:
            await button.callback(i)
            self.assertTrue(self.view().children[0].disabled)
            self.assertIn("hết 5 lượt", i.edit_original_response.call_args.kwargs["embed"].description)
            i.id = 8
            await self.cog.open(i, "random", fresh=True)
            self.assertIn("hết 5 lượt", i.edit_original_response.call_args.kwargs["content"])
            wait.assert_awaited_once_with(5)
        await self.cog.open(i, "bloxfruit", fresh=True)
        self.assertTrue(self.view().children[0].disabled)
        self.assertIn("<t:", i.edit_original_response.call_args.kwargs["embed"].description)
        self.assertEqual(self.cog.db.cash(7, 8), 50_000)

    async def test_roll_reentry_and_disconnection(self):
        i = self.i
        Market(self.cog.db.db).account(7, 8)
        self.cog.rolling.add((7, 8))
        await self.cog.open(i, "random")
        self.assertFalse(self.cog.db.inventory(7, 8))
        self.cog.rolling.clear()
        i.edit_original_response.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            await self.cog.open(i, "random", fresh=True)
        self.assertFalse(self.cog.rolling)
        self.assertEqual(list(self.cog.db.inventory(7, 8).values()), [[1,0]])
        self.assertEqual(self.cog.db.cash(7, 8), 50_000)

    async def test_art(self):
        self.assertEqual(len(CATALOG),44)
        self.assertEqual(len(TIERS),5)
        with Image.open(BytesIO(fruit_art.distribution())) as chart:
            chart.verify()
        with Image.open(BytesIO(await asyncio.to_thread(fruit_art.animation))) as gif:
            self.assertEqual(gif.n_frames, 40)
            self.assertEqual(sum(gif.seek(i) or gif.info["duration"] for i in range(gif.n_frames)), 5000)
        for tier in TIERS:
            names=[f.name for f in CATALOG.values() if f.tier==tier]
            with Image.open(BytesIO(fruit_art.table(tier,names))) as picture:
                ink = tuple(bytes.fromhex(TIERS[tier][1:]))
                for left, right in [(98,335), (354,522)]:
                    self.assertIn(ink, picture.crop((left,115,right,184)).getdata())
