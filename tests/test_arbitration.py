"""只用临时 SQLite 库，核对独立讨论和原有评审规则。"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from dspm import server
from dspm.store import Store, StoreError


class ArbitrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, local_enabled=False, auto_sync=False)
        self.db = self.app.store

        def member(name, level=5):
            uid = self.db.create_user(name, "unused", name, level=level)
            return self.db.get_user(uid)

        self.author = member("作者")
        self.reporter = member("举报人")
        self.judge = member("评审")
        self.officer = member("风纪委员", 3)
        self.guest = member("游客", 6)
        self.admin = member("管理员", 2)
        self.bp = self.db.insert_blueprint({"fingerprint": "original", "title": "测试蓝图",
                                            "author_id": self.author["id"]})
        self.rid = self.db.create_report(self.reporter, self.bp, "产量偏低", "低于标注")["id"]
        self.case = self.db.create_arbitration(self.rid, self.author, "请核对增产剂")
        self.cid = self.case["id"]

    def post(self, user, text, key=None):
        request = {"user": user, "body": {"text": text, "request_id": key}}
        return server.api_arbitration_comment(self.app, request, str(self.cid))

    def read(self, before=None):
        args = {} if before is None else {"before": [str(before)]}
        return server.api_arbitration_comments(self.app, {"user": None, "args": args}, str(self.cid))

    def test_parties_may_discuss_but_cannot_vote_or_settle(self):
        for person in (self.author, self.reporter):
            self.post(person, "补充条件", "sample")
            with self.assertRaises(StoreError):
                self.db.vote_arbitration(self.cid, person, 1)
            with self.assertRaises(server.ApiError) as denied:
                server.api_admin_settle_arbitration(self.app, {"user": person}, str(self.cid))
            self.assertEqual(denied.exception.status, 403)
        case = self.db.get_arbitration_case(self.cid)
        self.assertEqual((case["comment_count"], case["juror_count"], case["votes"]), (2, 0, []))
        rows = self.read()["items"]
        self.assertEqual([r["user_name"] for r in rows], ["举报人", "作者"])
        self.assertTrue(all(type(row["sponsor_active"]) is bool for row in rows))
        self.assertEqual(rows[0]["user_level"], self.reporter["level"])
        self.assertFalse({"password_hash", "request_id", "points"} & rows[0].keys())

    def test_invalid_and_guest_posts_rejected_and_role_rechecked(self):
        for user, status in ((None, 401), (self.guest, 403)):
            with self.assertRaises(server.ApiError) as denied:
                self.post(user, "不可发表")
            self.assertEqual(denied.exception.status, status)
        for text in (None, [], True, "  ", "a\x00b", "\ud800", "球" * 501):
            with self.assertRaises(server.ApiError):
                self.post(self.judge, text)
        for token in ("", 3, "x" * 65, "a b"):
            with self.assertRaises(server.ApiError):
                self.post(self.judge, "有效文字", token)
        self.db.update_user(self.judge["id"], level=6)
        with self.assertRaises(server.ApiError):
            self.post(self.judge, "角色已改变")
        self.assertEqual(self.read()["items"], [])

    def test_retry_never_duplicates_a_message_or_replaces_it(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.post(self.judge, "  复测  ", "once"), range(3)))
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertEqual(sum(r["created"] for r in results), 1)
        with self.assertRaises(server.ApiError):
            self.post(self.judge, "换一条", "once")
        self.assertEqual([r["text"] for r in self.read()["items"]], ["复测"])

    def test_newest_first_pagination_is_scoped_to_one_case(self):
        second = self.db.create_report(self.reporter, self.bp, "另一个问题")
        other = self.db.create_arbitration(second["id"], self.author)
        self.db.comment_arbitration(other["id"], self.author["id"], "另一案")
        for i in range(22):
            self.post(self.author, str(i))
        first = self.read()
        self.assertEqual([x["text"] for x in first["items"]], list(map(str, range(21, 1, -1))))
        self.post(self.author, "新发言")
        older = self.read(first["next_before"])
        self.assertEqual([x["text"] for x in older["items"]], ["1", "0"])
        self.assertIsNone(older["next_before"])
        for bad in ("x", -1, 0):
            with self.assertRaises(server.ApiError):
                self.read(bad)
        with self.assertRaises(server.ApiError) as missing:
            server.api_arbitration_comments(self.app, {}, "99999")
        self.assertEqual(missing.exception.status, 404)

    def test_change_vote_keeps_discussion_and_closed_cases_are_read_only(self):
        duplicate = self.db.create_arbitration(self.rid, self.author, "重复申请")
        self.assertEqual((duplicate["id"], duplicate["appeal_text"]), (self.cid, "请核对增产剂"))
        self.post(self.judge, "补充说明")
        self.db.vote_arbitration(self.cid, self.judge, -1, "原理由")
        self.db.vote_arbitration(self.cid, self.judge, 1, "已更改理由")
        case = self.db.vote_arbitration(self.cid, self.officer, -1)
        self.assertEqual((case["juror_count"], case["problem_weight"], case["ok_weight"]), (2, 1, 10))
        closed = server.api_admin_settle_arbitration(self.app, {"user": self.admin}, str(self.cid))["case"]
        self.assertEqual(closed["result"], "ok")
        self.assertEqual(self.db.get_report(self.rid)["status"], "dismissed")
        with self.assertRaises(server.ApiError):
            self.post(self.author, "结案后不能追加")
        with self.assertRaises(StoreError):
            self.db.vote_arbitration(self.cid, self.judge, 1)
        with self.assertRaises(StoreError):
            self.db.admin_close_arbitration(self.cid)
        self.assertEqual([x["text"] for x in self.read()["items"]], ["补充说明"])

    def test_old_store_keeps_vote_reasons_and_deadline_settles_feedback(self):
        self.db.vote_arbitration(self.cid, self.judge, 1, "旧判词")
        with self.db.conn() as c:
            c.execute("DROP TABLE arbitration_comments")
            c.execute("UPDATE arbitration_cases SET deadline_at=1 WHERE id=?", (self.cid,))
        upgraded = Store(self.db.db_path)
        feedback = upgraded.list_feedback_for_user(self.reporter["id"])["reported"]
        self.assertEqual(feedback[0]["status"], "arbitration_void")
        case = upgraded.get_arbitration_case(self.cid)
        self.assertEqual(case["votes"][0]["comment"], "旧判词")
        self.assertEqual(case["comment_count"], 0)
        with self.assertRaises(StoreError):
            upgraded.comment_arbitration(self.cid, self.judge["id"], "超时")
