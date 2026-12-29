"""账号迁移兼容性和蓝图归属。"""

import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from dspm import auth, permissions, server
from dspm.store import Store


class AccountTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(Path(tmp.name), auto_sync=False)
        self.db = self.app.store

    def test_upgrade_preserves_login_without_plaintext(self):
        uid = self.db.create_user("test", auth.hash_password("example1"), "测试")
        with self.db.conn() as c:
            c.execute("ALTER TABLE users ADD COLUMN initial_password TEXT NOT NULL DEFAULT ''")
            c.execute("UPDATE users SET initial_password='example1'")
        db = Store(self.db.db_path)
        user = db.get_user(uid)
        self.assertEqual(user["initial_password"], "")
        self.assertTrue(auth.verify_password("example1", user["password_hash"]))
        server.api_account_password(self.app, {
            "user": user, "body": {"old_password": "example1", "new_password": "example2"}})
        self.assertEqual(db.get_user(uid)["initial_password"], "")
        self.assertTrue(auth.verify_password("example2", db.get_user(uid)["password_hash"]))
        self.assertNotIn("initial_password", db.list_users()[0])

        # 旧版脚本仍可传入这些参数，兼容列保持空值。
        legacy = db.create_user("legacy", "stored-hash", "旧作者", initial_password="unused")
        db.set_password_hash(legacy, "new-hash", plain_password="unused")
        self.assertEqual(db.get_user(legacy)["initial_password"], "")
        self.assertEqual(db.get_user(legacy)["password_hash"], "new-hash")

    def test_interrupted_upgrade_can_retry_without_losing_admin(self):
        class InterruptedStore(Store):
            def _migrate(self, c):
                super()._migrate(c)
                raise RuntimeError("模拟升级中断")

        path = self.app.data_dir / "legacy.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, display_name TEXT,
                                    password_hash TEXT, role TEXT, created_at INTEGER);
                INSERT INTO users VALUES (1, 'owner', '管理员', 'stored-hash', 'admin', 1);
            """)
        with self.assertRaises(RuntimeError):
            InterruptedStore(path)
        with closing(sqlite3.connect(path)) as db:
            self.assertNotIn("level", [row[1] for row in db.execute("PRAGMA table_info(users)")])
        self.assertEqual(Store(path).get_user(1)["level"], 1)

    def test_missing_claim_column_preserves_logged_in_authors_on_upgrade(self):
        uid = self.db.create_user("author", "unused", "旧作者", is_author=1)
        self.db.touch_login(uid)
        first_login = self.db.get_user(uid)["first_login_at"]
        bid = self.db.insert_blueprint({"fingerprint": "sample", "author_id": uid, "author_name": "旧作者"})
        self.db.set_setting("formal_release_at", str(int(time.time()) - 366 * 86400))
        with self.db.conn() as db:
            db.execute("ALTER TABLE users DROP COLUMN claimed_at")
        upgraded = server.App(self.app.data_dir, local_enabled=False, auto_sync=False).store
        self.assertEqual(upgraded.get_user(uid)["claimed_at"], first_login)
        self.assertEqual(upgraded.get_blueprint(bid)["author_id"], uid)

    def test_old_null_claims_do_not_remove_logged_in_or_admin_accounts(self):
        uid = self.db.create_user("author", "unused", "曾登录", is_author=1)
        self.db.touch_login(uid)
        self.db.update_user(uid, claimed_at=None)
        owner = self.db.create_user("owner", "unused", "管理员", role="admin", level=1, is_author=1)
        active = self.db.create_user("active", "unused", "登录中", is_author=1)
        self.db.create_session(active, "active-session")
        self.db.set_setting("formal_release_at", str(int(time.time()) - 366 * 86400))
        upgraded = Store(self.db.db_path)
        self.assertEqual(server.expire_unclaimed_authors(upgraded)["expired"], 0)
        self.assertIsNotNone(upgraded.get_user(uid))
        self.assertIsNotNone(upgraded.get_user(owner))
        self.assertIsNotNone(upgraded.get_user_by_session("active-session"))

    def test_failed_admin_edit_rolls_back_profile_password_and_sessions(self):
        admin = self.db.create_user("admin", "unused", "管理员", role="admin")
        uid = self.db.create_user("member", "old-hash", "原名")
        self.db.create_session(uid, "old-session")
        req = {"user": self.db.get_user(admin), "body": {"display_name": "新名", "password": "短"}}
        with self.assertRaises(server.ApiError):
            server.api_admin_user_edit(self.app, req, str(uid))
        self.assertEqual(self.db.get_user(uid)["display_name"], "原名")
        with self.db.conn() as db:
            db.execute("CREATE TRIGGER fail_logout BEFORE DELETE ON sessions"
                       " BEGIN SELECT RAISE(ABORT, '模拟会话更新失败'); END")
        req["body"]["password"] = "newpass"
        with self.assertRaises(sqlite3.IntegrityError):
            server.api_admin_user_edit(self.app, req, str(uid))
        old = self.db.get_user_by_session("old-session")
        self.assertEqual((old["display_name"], old["password_hash"]), ("原名", "old-hash"))

    def test_first_admin_cannot_be_created_twice(self):
        admin = self.db.create_user("owner", "unused", "管理员", role="admin")
        # 首次初始化页面的检查可能先于另一个窗口的提交。
        with patch.object(self.db, "count_users", return_value=0):
            with self.assertRaises(server.ApiError):
                server.api_setup(self.app, {"body": {"username": "second", "password": "newpass"}})
        self.assertEqual(self.db.count_users(), 1)
        uid = self.db.create_user("member", "unused", "用户")
        req = {"user": self.db.get_user(admin), "body": {"level": 1}}
        with self.assertRaises(server.ApiError):
            server.api_admin_user_level(self.app, req, str(uid))
        self.assertEqual(self.db.get_user(uid)["level"], 5)

    def test_author_and_uploader_ids_determine_ownership(self):
        ids = [self.db.create_user(f"person{i}", "unused", "同名") for i in range(3)]
        bid = self.db.insert_blueprint({"fingerprint": "sample", "author_name": "同名",
                                        "author_id": ids[0], "uploader_id": ids[1]})
        bp = self.db.get_blueprint(bid)
        self.db.create_report(self.db.get_user(ids[2]), bid, "说明有误")
        for uid in ids:
            expected = uid in ids[:2]
            self.assertEqual(permissions.can_edit_blueprint(self.db.get_user(uid), bp), expected)
            self.assertEqual(bool(self.db.list_blueprints(owner_id=uid)["total"]), expected)
            self.assertEqual(bool(self.db.list_feedback_for_user(uid)["authored"]), expected)
