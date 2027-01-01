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
from fruit import CATALOG, TIERS, Collection, DAY, parse_items
from market import CAPITAL, Market, TradeError
from storage import Store


def fixture():
    return {n: replace(f, price=p) for n, f, p in [
        ("Blade", CATALOG["Blade"], 100), ("Ice", CATALOG["Ice"], 150),
        ("Rocket", CATALOG["Rocket"], 151), ("Light", CATALOG["Light"], 200),
        ("Spin", CATALOG["Spin"], 250), ("Dragon East", CATALOG["Dragon East"], 500),
        ("Bomb", CATALOG["Bomb"], 300), ("Ghost", CATALOG["Ghost"], None)]}


class CollectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"db.sqlite3"
        self.setup_db()
        for uid in (11, 12, 13):
            self.market.account(1, uid)

    def setup_db(self):
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.market = Market(self.store.db)
        self.db = Collection(self.store.db, fixture())

    def seed(self, guild, user, name, price, request):
        with self.store.db:
            self.db._credit(guild, user, {name:1})
            self.db._pay(request, guild, user, -price)

    def test_persistence_and_exact_balance(self):
        self.seed(1,11,"Blade",100,1)
        self.store.close()
        self.setup_db()
        self.assertEqual(self.db.inventory(1,11), {"Blade":[1,0,0]})
        self.assertEqual(self.db.cash(1,11), CAPITAL-100)
        self.assertEqual(self.market.fruit_flow(1,11), -100)
        self.assertFalse(self.db.inventory(2,11))
        with self.assertRaises(TradeError):
            self.db.cash(2,11)

    def test_listing_expiry_during_downtime(self):
        with patch("fruit.time.time", return_value=500):
            self.seed(1, 11, "Blade", 100, 1)
            self.db.post(1, 11, {"Blade": 1}, 2, price=151)
            offer, = self.db.offers(1, "ah")
        self.store.close()
        self.setup_db()
        with patch("fruit.time.time", return_value=500+DAY-1):
            self.assertEqual(self.db.inventory(1, 11)["Blade"], [1,1,0])
            with self.assertRaises(TradeError):
                self.db.post(1, 11, {"Blade": 1}, 3, want={"Ice": 1})
        with patch("fruit.time.time", return_value=500+DAY):
            self.assertEqual(self.db.inventory(1, 11)["Blade"], [1,0,0])
            self.assertFalse(self.db.offers(1, "ah"))
            with self.assertRaises(TradeError):
                self.db.settle(1, 12, offer, 4)

    def test_buy_once_and_no_self_dealing(self):
        self.seed(1, 11, "Blade", 100, 1)
        self.db.post(1, 11, {"Blade": 1}, 2, price=200)
        offer, = self.db.offers(1, "ah")
        for guild, buyer, cancel in [(1,11,False), (1,12,True), (2,12,False)]:
            with self.assertRaises(TradeError):
                self.db.settle(guild, buyer, offer, 3, cancel=cancel)
        with self.assertRaises(TradeError):
            self.db.settle(1, 12, replace(offer,price=1), 3)
        self.db.settle(1, 12, offer, 3)
        second = Store(self.path)
        self.addCleanup(second.close)
        with self.assertRaises(TradeError):
            Collection(second.db, fixture()).settle(1, 13, offer, 4)
        self.assertEqual(self.db.inventory(1, 12), {"Blade":[1,0,0]})
        self.assertFalse(self.db.inventory(1, 11))
        self.assertEqual(self.db.cash(1, 12), CAPITAL-200)
        self.assertEqual(self.db.cash(1, 11), CAPITAL+100)
        self.assertEqual(self.market.fruit_flow(1,11),100)
        self.assertEqual(self.db.cash(1, 13), CAPITAL)

    def test_insufficient_money_and_cancel(self):
        self.seed(1, 11, "Blade", 100, 1)
        self.db.post(1, 11, {"Blade":1}, 2, price=CAPITAL+1)
        offer, = self.db.offers(1, "ah")
        with self.assertRaises(TradeError):
            self.db.settle(1, 12, offer, 3)
        self.assertEqual(self.db.offers(1, "ah"), [offer])
        self.db.settle(1, 11, offer, 4, cancel=True)
        self.assertEqual(self.db.inventory(1, 11)["Blade"], [1,0,0])
        self.assertEqual(self.db.cash(1, 12), CAPITAL)

    def test_failed_delivery_rolls_back_both_wallets_and_reopens_offer(self):
        self.seed(1,11,"Blade",100,1)
        self.db.post(1,11,{"Blade":1},2,price=750)
        offer, = self.db.offers(1,"ah")
        self.store.db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON fruit_inventory
                              WHEN NEW.user=12 BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.settle(1,12,offer,3)
        self.assertEqual(self.db.cash(1,11), CAPITAL-100)
        self.assertEqual(self.db.cash(1,12), CAPITAL)
        self.assertEqual(self.db.inventory(1,11), {"Blade":[1,1,0]})
        self.assertFalse(self.db.inventory(1,12))
        self.assertEqual(self.db.offers(1,"ah"), [offer])
        self.store.db.execute("DROP TRIGGER reject")
        self.db.settle(1,12,offer,3)
        self.assertEqual(self.db.inventory(1,12), {"Blade":[1,0,0]})

    def test_trade_limit_and_multiple_items(self):
        for a,b in [("Blade","Rocket"), ("Rocket","Blade"), ("Blade","Blade")]:
            with self.assertRaises(TradeError):
                self.db.validate_trade({a:1},{b:1})
        self.db.validate_trade({"Blade":1},{"Ice":1})
        self.seed(1,11,"Blade",100,1)
        self.seed(1,11,"Ice",150,2)
        self.db.post(1,11,{"Blade":1,"Ice":1},3,want={"Spin":1})
        offer, = self.db.offers(1,"trade")
        with self.assertRaises(TradeError):
            self.db.settle(1,12,offer,4)
        self.assertEqual(self.db.inventory(1,11)["Ice"], [1,0,1])
        self.seed(1,12,"Spin",250,5)
        self.db.settle(1,12,offer,6)
        self.assertEqual(self.db.inventory(1,11), {"Spin":[1,0,0]})
        self.assertEqual(self.db.inventory(1,12), {"Ice":[1,0,0],"Blade":[1,0,0]})
        self.assertEqual(self.db.cash(1,11), self.db.cash(1,12))

    def test_top_distinct_and_input(self):
        self.assertEqual(parse_items("rocket*2, Dragon_east"), {"Rocket":2,"Dragon East":1})
        for text in ("", "Spin*0", "Spin*-1", "fake", "Spin,Spin", "Blade*1.0", "Ice*9999999"):
            with self.assertRaises(TradeError):
                parse_items(text)
        for n, f in enumerate(fixture().values()):
            if f.price:
                self.seed(1,11,f.name,f.price,n+1)
        self.seed(1,11,"Blade",100,33)
        self.assertEqual(list(self.db.top(1,11)), ["Dragon East","Bomb","Spin","Light","Rocket"])

    def test_user_price_list_and_limit(self):
        db = Collection(self.store.db)
        self.assertEqual(db.value({"Magnet":1}), 6000000)
        self.assertEqual(db.value({"Eagle":1}), 550000)
        self.assertEqual(db.value({"Dragon East":1, "Dragon West":1, "Dragon North":1}), 45000000)
        self.assertTrue(all(f.price and f.price > 0 for f in CATALOG.values()))
        db.validate_trade({"Venom":1}, {"Control":1})
        with self.assertRaises(TradeError):
            db.validate_trade({"Magnet":1}, {"Control":1, "Rocket":1})


    def test_upgrade_each_tier_persists_without_cash_changes(self):
        db = Collection(self.store.db)
        routes = [("Rocket","Ice"),("Ice","Light"),("Light","Portal"),("Portal","Dragon North")]
        with db.db:
            db._credit(1,11,{n:8 for n,_ in routes})
        for req,(source,target) in enumerate(routes,1):
            db.upgrade(1,11,{source:8},target,req)
        self.store.close()
        self.setup_db()
        db = Collection(self.store.db)
        self.assertEqual(db.inventory(1,11), {n:[1,0,0] for _,n in routes})
        self.assertEqual(db.cash(1,11), CAPITAL)
        self.assertEqual(self.market.fruit_flow(1,11), 0)

    def test_upgrade_rechecks_materials_and_rolls_back(self):
        db = Collection(self.store.db)
        with db.db:
            db._credit(1,11,{"Spin":3,"Rocket":5})
        parts = {"Spin":3,"Rocket":5}
        db.check_upgrade(1,11,parts,"Ice")
        db.post(1,11,{"Rocket":1},1,price=10)
        db.post(1,11,{"Spin":1},2,want={"Rocket":1})
        self.assertEqual(db.materials(1,11)["Common"], {"Spin":2,"Rocket":4})
        with self.assertRaises(TradeError):
            db.upgrade(1,11,parts,"Ice",3)
        for offer in db.offers(1,None):
            db.settle(1,11,offer,10+offer.id,cancel=True)
        db.db.execute("""CREATE TRIGGER no_ice BEFORE UPDATE ON fruit_inventory
                         WHEN NEW.name='Ice' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            db.upgrade(1,11,parts,"Ice",4)
        self.assertEqual(db.materials(1,11)["Common"], parts)
        db.db.execute("DROP TRIGGER no_ice")
        db.upgrade(1,11,parts,"Ice",4)
        self.assertEqual(db.inventory(1,11), {"Ice":[1,0,0]})

    def test_invalid_upgrades_and_duplicate_confirmation(self):
        db = Collection(self.store.db)
        with db.db:
            db._credit(1,11,{"Rocket":16,"Ice":4,"Magnet":8})
        for parts,target in [({"Rocket":7},"Ice"), ({"Rocket":9},"Ice"), ({"Rocket":8},"Light"),
                             ({"Rocket":8},"Blade"), ({"Magnet":8},"Kitsune"),
                             ({"Rocket":4,"Ice":4},"Light"), ({"Rocket":8},"unknown"),
                             ({"Rocket":9,"Blade":-1},"Ice"), ({"Rocket":8.0},"Ice")]:
            with self.assertRaises(TradeError):
                db.upgrade(1,11,parts,target,1)
        for g,u in [(2,11),(1,12)]:
            with self.assertRaises(TradeError):
                db.upgrade(g,u,{"Rocket":8},"Ice",1)
        db.upgrade(1,11,{"Rocket":8},"Ice",1)
        with self.assertRaises(TradeError):
            db.upgrade(1,11,{"Rocket":8},"Ice",1)
        self.assertEqual(db.inventory(1,11), {"Rocket":[8,0,0],"Ice":[5,0,0],"Magnet":[8,0,0]})

    def test_eight_distinct_legendary_materials(self):
        parts = parse_items("Spider, Quake, Sound, Love, Pain, Creation, Portal, Phoenix", limit=8)
        db = Collection(self.store.db)
        with db.db:
            db._credit(1,11,parts)
        db.upgrade(1,11,parts,"Kitsune",9)
        self.assertEqual(db.inventory(1,11), {"Kitsune":[1,0,0]})


class MenuTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.engine = Market(store.db)
        self.engine.account(7,8)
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
        for cmd in ("random","bloxfruit","storage","trade","ah","show","upgrade"):
            await self.cog.open(self.i,cmd,fresh=True)
            if cmd == "show":
                self.assertIsNone(self.view())
                continue
            view = self.view()
            self.assertLessEqual(len(view.to_components()),5)
            self.i.user.id = 10
            self.assertFalse(await view.interaction_check(self.i))
            self.i.user.id = 8
        self.assertEqual(self.cog.db.cash(7,8), CAPITAL)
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
        self.assertEqual(self.cog.db.cash(7,8), CAPITAL)

    async def test_read_only_catalog_and_player_listing(self):
        i = self.i
        await self.cog.open(i,"bloxfruit",fresh=True)
        for tier in TIERS:
            await self.view().catalog(i,tier)
            self.assertFalse(any(m.row==1 for m in self.view().children))
            self.assertEqual(self.cog.db.cash(7,8),CAPITAL)
        await self.cog.open(i,"bloxfruit",fresh=True)
        self.assertFalse(self.cog.db.inventory(7,8))
        self.assertFalse(any("Mua" in str(getattr(b, "label", "")) for b in self.view().children))
        with self.cog.db.db:
            self.cog.db._credit(7,8,{"Blade":1})
        await self.cog.open(i,"ah")
        await next(b for b in self.view().children if b.label=="Đăng bán").callback(i)
        form = i.response.send_modal.call_args.args[0]
        form.give._value, form.want._value = "Blade", "250"
        i.id=8
        await form.on_submit(i)
        await self.view().children[0].callback(i)
        self.assertEqual(self.cog.db.inventory(7,8)["Blade"], [1,1,0])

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
        targets = self.view().children[0]
        self.assertEqual({CATALOG[o.value].tier for o in targets.options},{"Uncommon"})
        targets._values = ["Ice"]
        await targets.callback(i)
        form = i.response.send_modal.call_args.args[0]
        self.assertEqual(form.ingredients.default,"Rocket*5, Spin*3")
        form.ingredients._value = "Rocket*4, Spin*4"
        await form.on_submit(i)
        self.assertEqual(self.cog.db.inventory(7,8)["Rocket"][0],5)
        await self.view().children[0].callback(i)
        self.assertEqual(self.cog.db.inventory(7,8),{"Rocket":[1,0,0],"Blade":[2,0,0],"Ice":[1,0,0]})

    async def test_art(self):
        self.assertEqual(len(CATALOG),44)
        self.assertEqual(len(TIERS),5)
        with Image.open(BytesIO(fruit_art.distribution())) as chart:
            chart.verify()
        with Image.open(BytesIO(await asyncio.to_thread(fruit_art.showcase, "Spin"))) as gif:
            self.assertGreater(gif.n_frames, 1)
        for tier in TIERS:
            names=[f.name for f in CATALOG.values() if f.tier==tier]
            with Image.open(BytesIO(fruit_art.table(tier,names))) as picture:
                ink = tuple(bytes.fromhex(TIERS[tier][1:]))
                for left, right in [(98,335), (354,522)]:
                    self.assertIn(ink, picture.crop((left,115,right,184)).getdata())
