"""新版关联和反馈状态使用同一个事务，旧稿重试不能覆盖新反馈。"""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from dspm import server


class VersionLinkTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, local_enabled=False, auto_sync=False)
        self.db = self.app.store
        self.uid = self.db.create_user("author", "unused", "作者")
        self.other = self.db.create_user("other", "unused", "另一人")
        self.user = self.db.get_user(self.uid)
        self.old, self.second, self.third = [
            self.db.insert_blueprint({"fingerprint": str(i), "author_id": self.uid}) for i in range(3)]
        self.rid = self.db.create_report(self.db.get_user(self.other), self.old, "有待修正")["id"]

    def report_link(self, target, **condition):
        body = {"new_blueprint_id": target, **condition}
        req = {"user": self.user, "body": body}
        return server.api_report_new_version(self.app, req, str(self.rid))["report"]

    def link(self, source, target):
        req = {"user": self.user, "body": {"new_blueprint_id": target}}
        return server.api_blueprint_new_version(self.app, req, str(source))

    def test_stale_draft_conflicts_but_retry_preserves_progress(self):
        self.report_link(self.second, expected_new_blueprint_id=None)
        self.report_link(self.third, expected_new_blueprint_id=self.second)
        with self.assertRaises(server.ApiError) as err:
            self.report_link(self.second, expected_new_blueprint_id=None)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.db.latest_version(self.old), self.third)
        self.db.create_arbitration(self.rid, self.user)
        with self.db.conn() as db:
            db.execute("UPDATE reports SET new_version_at=10, reporter_ack_at=20 WHERE id=?", (self.rid,))
        report = self.report_link(self.third, expected_new_blueprint_id=self.second)
        self.assertEqual(report["status"], "arbitration")
        self.assertEqual((report["new_version_at"], report["reporter_ack_at"]), (10, 20))
        with self.assertRaises(server.ApiError) as err:
            self.report_link(self.second, expected_new_blueprint_id=self.third)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.db.get_report(self.rid)["new_blueprint_id"], self.third)

    def test_legacy_request_can_link_but_not_reopen_a_closed_report(self):
        self.db.close_report(self.rid, self.uid)
        with self.assertRaises(server.ApiError) as err:
            self.report_link(self.second)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.db.get_report(self.rid)["status"], "resolved")
        self.assertIsNone(self.db.latest_version(self.old))
        self.rid = self.db.create_report(self.db.get_user(self.other), self.old, "补充")["id"]
        self.report_link(self.second)
        self.assertEqual(self.db.latest_version(self.old), self.second)

    def test_only_one_simultaneous_initial_link_is_accepted(self):
        def submit(target):
            try:
                self.report_link(target, expected_new_blueprint_id=None)
                return 200
            except server.ApiError as exc:
                return exc.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(submit, [self.second, self.third])), [200, 409])
        linked = self.db.get_report(self.rid)["new_blueprint_id"]
        self.assertEqual(self.db.latest_version(self.old), linked)

    def test_failed_report_update_also_rolls_back_version(self):
        with self.db.conn() as db:
            db.execute("CREATE TRIGGER fail_report BEFORE UPDATE ON reports"
                       " BEGIN SELECT RAISE(ABORT, '模拟写入失败'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.report_link(self.second)
        self.assertEqual(self.db.get_report(self.rid)["status"], "open")
        self.assertIsNone(self.db.latest_version(self.old))

    def test_invalid_links_leave_the_existing_version_intact(self):
        unrelated = self.db.insert_blueprint({"fingerprint": "other", "author_id": self.other})
        self.link(self.old, self.second)
        self.link(self.second, self.third)
        with self.assertRaises(server.ApiError):
            self.link(self.third, self.old)
        self.db.update_blueprint(self.third, status="hidden")
        self.assertIsNone(self.db.latest_version(self.second))
        for target in (self.old, unrelated, self.third):
            with self.subTest(target=target):
                with self.assertRaises(server.ApiError):
                    self.link(self.old, target)
                with self.assertRaises(server.ApiError):
                    self.report_link(target)
        self.assertEqual(self.db.latest_version(self.old), self.second)
        self.assertEqual(self.db.get_report(self.rid)["status"], "open")
