"""收藏和浏览记录的接口回归，用临时 SQLite 库和真实蓝图原件。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm import personal, server
from dspm.backup import create_backup, restore_backup
from dspm.store import Store


class PersonalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = server.App(self.root / "库", local_enabled=False, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.db = self.app.store
        self.author = self.db.get_user(self.db.create_user("owner", "unused", "作者", role="admin"))
        self.reader = self.db.get_user(self.db.create_user("reader", "unused", "读者"))
        self.uid = self.reader["id"]
        self.db.add_points(self.uid, 10)
        fixture = Path(__file__).parent / "fixtures" / "blueprint1.txt"
        self.code = fixture.read_text(encoding="utf-8").strip()
        bp = self.call(server.api_upload, user=self.author, text=self.code, title="Alpha 产线", price=3)
        self.bid = bp["blueprint"]["id"]

    def call(self, handler, *parts, user=None, **body):
        return handler(self.app, {"user": user or self.reader, "body": body}, *parts)

    def listing(self, collection, user=None, **params):
        args = {k: [str(v)] for k, v in params.items()}
        return server.api_personal_list(self.app, {"user": user or self.reader, "args": args}, collection)

    def test_login_required_and_invalid_writes_rejected(self):
        for handler, args in ((server.api_personal_list, ("favorites",)), (server.api_favorite, ()),
                              (server.api_recording, ()), (server.api_record_visit, ()),
                              (server.api_history_remove, (str(self.bid),)), (server.api_history_clear, ())):
            with self.subTest(handler=handler.__name__):
                with self.assertRaises(server.ApiError) as err:
                    handler(self.app, {"user": None}, *args)
                self.assertEqual(err.exception.status, 401)
        for handler, body in ((server.api_favorite, {"blueprint_id": self.bid, "on": 1}),
                              (server.api_favorite, {"blueprint_id": True, "on": True}),
                              (server.api_record_visit, {"blueprint_id": 2**63}),
                              (server.api_recording, {"enabled": "false"}),
                              (server.api_history_clear, {"confirm": 1})):
            with self.subTest(body=body):
                with self.assertRaises(server.ApiError) as err:
                    self.call(handler, **body)
                self.assertEqual(err.exception.status, 400)

    def test_queued_visit_cannot_be_charged_to_a_different_account(self):
        self.call(server.api_recording, enabled=True)
        with self.assertRaises(server.ApiError) as err:
            self.call(server.api_record_visit, blueprint_id=self.bid, expected_user_id=self.author["id"])
        self.assertEqual(err.exception.status, 409)
        self.assertFalse(self.listing("history")["items"])

    def test_favorites_are_private_idempotent_and_free(self):
        with patch("dspm.personal.time") as clock:
            for instant in (123, 456):
                clock.time.return_value = instant
                saved = self.call(server.api_favorite, blueprint_id=self.bid, on=True)
                self.assertTrue(saved["favorited"])
        items = self.listing("favorites")["items"]
        self.assertEqual([(x["id"], x["saved_at"]) for x in items], [(self.bid, 123)])
        self.assertFalse(self.listing("favorites", user=self.author, user_id=self.uid)["items"])
        self.call(server.api_favorite, user=self.author, user_id=self.uid, blueprint_id=self.bid, on=False)
        self.call(server.api_recording, enabled=True)
        bp = self.call(server.api_blueprint_detail, str(self.bid))["blueprint"]
        self.assertTrue(bp["favorited"] and bp["history_enabled"])
        self.assertFalse(self.listing("history")["items"])  # 读详情本身不写入历史
        self.call(server.api_record_visit, blueprint_id=self.bid)
        self.assertTrue(self.listing("history")["items"][0]["favorited"])
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertEqual(self.db.get_wallet(self.author["id"])["points"], 0)
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))
        self.assertEqual(self.db.get_blueprint(self.bid)["use_count"], 0)

    def test_hidden_blueprint_can_still_be_removed(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        self.db.update_blueprint(self.bid, status="hidden")
        for collection in ("favorites", "history"):
            self.assertEqual(self.listing(collection)["total"], 0)
        with self.assertRaises(server.ApiError) as err:
            self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.assertEqual(err.exception.status, 404)
        self.assertFalse(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        for _ in range(2):
            self.assertFalse(self.call(server.api_favorite, blueprint_id=self.bid, on=False)["favorited"])
        self.assertEqual(self.call(server.api_history_remove, str(self.bid))["removed"], 1)
        self.db.update_blueprint(self.bid, status="published")
        self.assertFalse(self.listing("favorites")["items"])

    def test_history_opt_in_pause_and_delete_are_account_scoped(self):
        self.assertFalse(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        for user in (self.author, self.reader):
            self.call(server.api_recording, user=user, enabled=True)
            self.assertTrue(self.call(server.api_record_visit, user=user, blueprint_id=self.bid)["recorded"])
        self.call(server.api_recording, enabled=False)
        self.assertFalse(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        self.assertFalse(self.listing("history")["history_enabled"])
        for count in (1, 0):
            self.assertEqual(self.call(server.api_history_remove, str(self.bid))["removed"], count)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        with self.assertRaises(server.ApiError):
            self.call(server.api_history_clear)
        self.assertEqual(self.call(server.api_history_clear, confirm=True)["removed"], 1)
        self.assertEqual(self.listing("history")["total"], 0)
        other = self.listing("history", user=self.author)
        self.assertTrue(other["history_enabled"])
        self.assertEqual(other["items"][0]["id"], self.bid)

    def test_recent_100_distinct_same_second_and_filtered_pages(self):
        self.call(server.api_recording, enabled=True)
        ids = [self.bid] + [self.db.insert_blueprint({
            "fingerprint": f"{i:032X}", "title": f"Beta {i}", "author_name": "北极星",
            "kind": "mecha" if i % 2 else "factory"}) for i in range(1, 101)]
        with patch("dspm.personal.time") as clock:
            clock.time.return_value = 123
            for bid in [*ids, ids[5]]:
                self.call(server.api_record_visit, blueprint_id=bid)
        first = self.listing("history", page_size=999)
        last = self.listing("history", page=99, page_size=50)
        self.assertEqual((first["total"], first["page_size"], last["page"], last["pages"]), (100, 50, 2, 2))
        self.assertEqual([x["id"] for x in first["items"] + last["items"]],
                         [ids[5]] + [bid for bid in reversed(ids[1:]) if bid != ids[5]])
        filtered = self.listing("history", q=" bETA ", kind="mecha", page_size=2)
        self.assertEqual(filtered["total"], 50)
        self.assertEqual([x["id"] for x in filtered["items"]], [ids[5], ids[99]])
        self.assertEqual(self.listing("history", q="北极星", kind="factory")["total"], 50)

    def test_zip_keeps_favorites_but_not_history_or_recording_preference(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        archive, dest = self.root / "蓝图库.zip", self.root / "恢复"
        create_backup(self.app.data_dir, archive)
        restore_backup(archive, dest)
        restored = Store(dest / "dspm.db")
        self.assertEqual(next((dest / "uploads").glob("*.txt")).read_text(encoding="utf-8"), self.code)
        self.assertEqual(personal.detail_state(restored, self.uid, self.bid),
                         {"favorited": True, "history_enabled": False})
        self.assertIsNone(restored.get_setting(f"record_history:{self.uid}"))
        self.assertEqual(personal.list_personal(restored, self.uid, history=True)["total"], 0)
        self.assertTrue(self.listing("history")["history_enabled"])
        self.assertEqual(self.listing("history")["total"], 1)
