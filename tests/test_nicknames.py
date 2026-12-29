"""昵称只约束新增或改名，不改登录账号和存量署名。"""

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from dspm import auth, cli, server
from dspm.store import Store, StoreError


class NicknameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, local_enabled=False, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.db = self.app.store

    def test_all_create_routes_check_unicode_length_without_truncation(self):
        admin = None
        for handler, name in ((server.api_setup, "戴森球计划工程师"),
                              (server.api_register, "abcdefgh"),
                              (server.api_admin_user_create, "🌌" * 8)):
            username = handler.__name__[:24]
            body = {"username": username, "password": "temporary", "display_name": name + "甲"}
            req = {"body": body, "user": admin}
            with self.subTest(handler=handler.__name__):
                with self.assertRaises(server.ApiError) as err:
                    handler(self.app, req)
                self.assertEqual(err.exception.status, 400)
                self.assertIn("昵称", err.exception.message)
                self.assertIsNone(self.db.get_user_by_username(username))
                body["display_name"] = f" {name}　"
                user = handler(self.app, req)["user"]
                self.assertEqual(user["display_name"], name)
                if handler is server.api_setup:
                    admin = user

    def test_blank_default_preserves_full_login_account(self):
        username = "long_account_number_1234"
        self.assertEqual(len(username), 24)
        body = {"username": username, "password": "temporary", "display_name": "  "}
        admin = server.api_setup(self.app, {"body": body})["user"]
        self.assertEqual((admin["username"], admin["display_name"]), (username, username[:8]))
        login = server.api_login(self.app, {"body": body})["user"]
        self.assertEqual(login["id"], admin["id"])
        for handler, account in ((server.api_register, "短账号"),
                                 (server.api_admin_user_create, "abcdefghijkl")):
            req = {"user": admin, "body": {"username": account, "password": "temporary"}}
            user = handler(self.app, req)["user"]
            self.assertEqual((user["username"], user["display_name"]), (account, account[:8]))

    def test_legacy_name_can_stay_when_editing_other_fields(self):
        admin = self.db.create_user("admin", "unused", "管理员", role="admin")
        uid = self.db.create_user("member", "old", "读者")
        original = "保留这个超过八个字的昵称"
        with self.db.conn() as db:  # 模拟旧客户端已保存的数据
            db.execute("UPDATE users SET display_name=? WHERE id=?", (original, uid))
        self.assertEqual(Store(self.db.db_path).get_user(uid)["display_name"], original)
        user = self.db.get_user(uid)
        body = {"display_name": original, "bio": "新的签名"}
        server.api_account_profile(self.app, {"user": user, "body": body})
        admin_req = {"user": self.db.get_user(admin), "body": {"display_name": original, "can_upload": True}}
        server.api_admin_user_edit(self.app, admin_req, str(uid))
        saved = self.db.get_user(uid)
        self.assertEqual((saved["display_name"], saved["bio"], saved["can_upload"]), (original, "新的签名", 1))
        for invalid in (" ", "123456789", original + "！", "\ud800", None, 123):
            with self.subTest(invalid=invalid), self.assertRaises(server.ApiError):
                server.api_account_profile(self.app, {"user": saved, "body": {
                    "display_name": invalid, "bio": "不应提交"}})
        self.assertEqual(self.db.get_user(uid)["bio"], "新的签名")
        server.api_account_profile(self.app, {"user": saved, "body": {"display_name": "🌌" * 8}})
        self.assertEqual(self.db.get_user(uid)["display_name"], "🌌" * 8)
        with self.assertRaises(StoreError):
            self.db.update_user(uid, display_name=original)

    def test_admin_invalid_rename_rolls_back_password_and_permissions(self):
        admin = self.db.create_user("admin", "unused", "管理员", role="admin")
        uid = self.db.create_user("user", "old", "原名")
        self.db.create_session(uid, "original")
        body = {"display_name": "123456789", "password": "temporary", "can_upload": True}
        req = {"user": self.db.get_user(admin), "body": body}
        with self.assertRaises(server.ApiError):
            server.api_admin_user_edit(self.app, req, str(uid))
        user = self.db.get_user_by_session("original")
        self.assertEqual((user["display_name"], user["password_hash"], user["can_upload"]), ("原名", "old", 0))
        body["display_name"] = "12345678"
        server.api_admin_user_edit(self.app, req, str(uid))
        self.assertEqual(self.db.get_user(uid)["display_name"], "12345678")
        self.assertTrue(auth.verify_password("temporary", self.db.get_user(uid)["password_hash"]))

    def test_cli_create_rejects_explicit_overflow_but_defaults_long_account(self):
        args = ["init-admin", "--username", "long_account", "--password", "temporary",
                "--data-dir", str(self.app.data_dir)]
        errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(errors):
            self.assertEqual(cli.main([*args, "--display-name", "🌌" * 9]), 2)
            self.assertEqual(self.db.count_users(), 0)
            self.assertEqual(cli.main(args), 0)
        self.assertIn("昵称", errors.getvalue())
        self.assertEqual(self.db.get_user_by_username("long_account")["display_name"], "long_acc")
