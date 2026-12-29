"""用临时库核对旧商城库存和蓝图公开装扮。"""

import tempfile
import unittest
from pathlib import Path

from dspm import economy
from dspm.store import Store, StoreError


class CosmeticsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "蓝图库.db"
        self.db = Store(self.path)
        self.db.ensure_shop_items()
        self.author = self.db.create_user("author", "unused", "南辰")
        self.uploader = self.db.create_user("uploader", "unused", "代传")
        for uid in (self.author, self.uploader):
            self.db.add_points(uid, 500)

    def test_collection_survives_reopening_and_switching_slots(self):
        with self.assertRaises(StoreError):
            self.db.equip_item(self.author, "frame_orbit")
        for code in ("frame_orbit", "frame_bolt", "border_gold"):
            self.db.buy_shop_item(self.author, code)
            self.db.equip_item(self.author, code)
        reopened = Store(self.path)
        reopened.ensure_shop_items()
        owned = {item["code"] for item in reopened.list_shop_items(self.author) if item["owned"]}
        self.assertEqual(owned, {"frame_orbit", "frame_bolt", "border_gold"})
        self.assertEqual(economy.equipped_of(reopened.get_user(self.author)),
                         {"avatar_frame": "frame_bolt", "blueprint_border": "border_gold"})
        with self.assertRaises(StoreError):
            reopened.buy_shop_item(self.author, "frame_bolt")
        self.assertEqual(reopened.equip_item(self.author, kind="avatar_frame"),
                         {"blueprint_border": "border_gold"})
        reopened.equip_item(self.author, "frame_orbit")
        self.assertEqual(reopened.get_wallet(self.author)["points"], 500 - 60 - 80 - 120)

    def test_cards_use_only_identified_authors_current_border(self):
        for uid, code in ((self.author, "border_aurora"), (self.uploader, "border_gold")):
            self.db.buy_shop_item(uid, code)
            self.db.equip_item(uid, code)
        self.db.set_sponsor(self.author, True)
        for i, (uid, name) in enumerate(((self.author, "南辰"), (self.author, "佚名"), (None, "南辰"))):
            self.db.insert_blueprint({"fingerprint": str(i), "author_name": name,
                                      "author_id": uid, "uploader_id": self.uploader})
        items = self.db.list_blueprints(viewer_id=self.uploader)["items"]
        self.assertEqual(len(items), 3)
        for bp in items:
            signed = bp["fingerprint"] == "0"
            self.assertEqual(bp["author_blueprint_border"], "border_aurora" if signed else "")
            self.assertEqual(bp["author_sponsor_active"], signed)
            self.assertNotIn("equipped", bp)
            self.assertNotIn("points", bp)
        self.db.equip_item(self.author, kind="blueprint_border")
        self.assertFalse(any(self.db.get_blueprint(bp["id"])["author_blueprint_border"] for bp in items))

    def test_unknown_or_damaged_legacy_slot_does_not_break_cards(self):
        bid = self.db.insert_blueprint({"fingerprint": "old", "author_id": self.author,
                                        "author_name": "南辰"})
        for value in ("{", '{"blueprint_border": []}', '{"blueprint_border":"future_item"}'):
            self.db.update_user(self.author, equipped=value)
            self.assertEqual(self.db.get_blueprint(bid)["author_blueprint_border"], "")
