"""管理端蓝图列表的按需加载、分页和单行更新。"""

import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from dspm import server

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QThreadPool, Qt
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
except ImportError:
    QApplication = None


class PreviewOptionTest(unittest.TestCase):
    def test_previews_disabled_skips_lookup_and_keeps_visibility_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = server.App(tmp, local_enabled=False, auto_sync=False)
            db = app.store
            bid = db.insert_blueprint({"fingerprint": "sample"})
            db.set_preview(bid, "data:image/png;base64,example")
            db.insert_blueprint({"fingerprint": "other", "status": "hidden"})
            req = {"user": None, "args": {}}
            default = server.api_blueprints(app, req)
            self.assertEqual(default["items"][0]["preview"], "data:image/png;base64,example")
            req["args"]["previews"] = ["0"]
            with patch.object(db, "get_previews") as lookup:
                result = server.api_blueprints(app, req)
                lookup.assert_not_called()
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["preview"], "")
            req["args"]["all"] = ["1"]
            with self.assertRaises(server.ApiError) as err:
                server.api_blueprints(app, req)
            self.assertEqual(err.exception.status, 403)


@unittest.skipUnless(QApplication, "需要 PySide6")
class AdminBlueprintPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        from dspm.desktop.app import AdminPage

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, local_enabled=False, auto_sync=False)
        db = self.app.store
        uid = db.create_user("admin", "unused", "管理员", role="admin")
        self.window = QMainWindow()
        self.addCleanup(self.window.close)
        self.window.user = self.user = db.get_user(uid)
        self.window.api = SimpleNamespace(get=Mock(side_effect=self._get), post=self._post)
        with db.conn() as c:
            c.executemany("INSERT INTO blueprints (fingerprint, title, author_name, created_at, updated_at)"
                          " VALUES (?,?,?,1,1)", [(str(i), f"蓝图{i}", "测试作者") for i in range(1, 102)])
        db.update_blueprint(1, status="hidden")
        self.page = AdminPage(self.window)
        self.window.setCentralWidget(self.page)
        self.window.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.page.refresh()
        self.window.show()
        self.qt.processEvents()

    def _get(self, url):
        route = urlsplit(url)
        req = {"user": self.user, "args": parse_qs(route.query)}
        handlers = {"/api/admin/invites": server.api_admin_invites, "/api/admin/users": server.api_admin_users,
                    "/api/levels": server.api_levels, "/api/admin/reports": server.api_admin_reports,
                    "/api/blueprints": server.api_blueprints}
        return handlers[route.path](self.app, req)

    def _post(self, url, body):
        _, bid, action = url.rsplit("/", 2)
        handler = {"status": server.api_admin_status, "author": server.api_admin_author}[action]
        return handler(self.app, {"user": self.user, "body": body}, bid)

    def _wait(self):
        deadline = time.monotonic() + 5
        while self.page.bp_request.loading and time.monotonic() < deadline:
            self.qt.processEvents()
            time.sleep(0.005)
        self.assertFalse(self.page.bp_request.loading, "管理端蓝图加载超时")
        self.qt.processEvents()

    def _open_blueprints(self):
        self.page.tabs.setCurrentIndex(1)
        self._wait()

    def _next(self):
        self.page.bp_next.click()
        self._wait()

    def test_lazy_load_and_page_past_first_hundred(self):
        p = self.page
        get = self.window.api.get
        self.assertFalse(any("/api/blueprints" in call.args[0] for call in get.call_args_list))
        get.reset_mock()
        self._open_blueprints()
        self.assertIn("previews=0", get.call_args.args[0])
        self.assertFalse(p.bp_prev.isEnabled())
        self._next()
        self._next()
        self.assertEqual(p.bp_table.rowCount(), 1)
        self.assertEqual(p.bp_table.item(0, 4).text(), "已下架")
        self.assertIn("第 3 / 3 页", p.bp_page_lbl.text())
        self.assertFalse(p.bp_next.isEnabled())
        p.bp_table.selectRow(0)
        p.bp_toggle.click()
        self.assertEqual(p.bp_table.item(0, 4).text(), "已发布")
        self.assertEqual(p.bp_toggle.text(), "下架")
        p.tabs.setCurrentIndex(0)
        p.tabs.setCurrentIndex(1)
        self.assertEqual(get.call_count, 3)
        p.bp_prev.click()
        self._wait()
        self.assertEqual(p.bp_page, 2)
        self.assertFalse(p.bp_toggle.isEnabled())

    def test_search_clear_and_empty_results(self):
        p = self.page
        self._open_blueprints()
        self._next()
        get = self.window.api.get
        get.reset_mock()
        p.bp_search.setText("不存在")
        p.bp_search.returnPressed.emit()
        p.bp_search.returnPressed.emit()
        self._wait()
        self.assertEqual(p.bp_page, 1)
        self.assertTrue(p.bp_empty.isVisible())
        self.assertFalse(p.bp_next.isEnabled())
        self.assertFalse(p.bp_edit.isEnabled())
        self.assertEqual(p.tabs.tabText(1), "蓝图 (0)")
        p.bp_search.clear()
        self._wait()
        self.assertFalse(p.bp_empty.isVisible())
        self.assertEqual(p.bp_table.rowCount(), 50)
        self.assertEqual(get.call_count, 2)

    def test_edit_last_match_moves_back_to_valid_page(self):
        p = self.page
        self._open_blueprints()
        p.bp_search.setText("测试作者")
        p.bp_search.returnPressed.emit()
        self._wait()
        self._next()
        self._next()
        p.bp_table.selectRow(0)
        with patch.object(QInputDialog, "getText", return_value=("新署名", True)):
            p.bp_author.click()
        self._wait()
        self.assertEqual(p.bp_search.text(), "测试作者")
        self.assertIn("第 2 / 2 页", p.bp_page_lbl.text())
        self.assertEqual(p.bp_table.rowCount(), 50)

    def test_refresh_keeps_search_and_page_and_reset_queries_once(self):
        p = self.page
        self._open_blueprints()
        p.bp_search.setText("测试作者")
        p.bp_search.returnPressed.emit()
        self._wait()
        self._next()
        p.refresh()
        self._wait()
        self.assertEqual(p.tabs.currentIndex(), 1)
        self.assertEqual(p.bp_search.text(), "测试作者")
        self.assertEqual(p.bp_page, 2)
        get = self.window.api.get
        get.reset_mock()
        p._reset_bp_search()
        self._wait()
        self.assertEqual(get.call_count, 1)
        self.assertEqual((p.bp_search.text(), p.bp_page), ("", 1))

    def test_failed_load_clears_stale_selection_and_can_retry(self):
        from dspm.desktop.api import ApiError

        p = self.page
        self._open_blueprints()
        p.bp_table.selectRow(0)
        with patch.object(self.window.api, "get", side_effect=ApiError("服务暂不可用")):
            self._next()
        self.assertIn("服务暂不可用", p.bp_empty.text())
        self.assertFalse(p.bp_edit.isEnabled())
        p._load_blueprints()
        self._wait()
        self.assertIn("第 2 / 3 页", p.bp_page_lbl.text())

    def test_switching_away_discards_pending_results(self):
        started, release = threading.Event(), threading.Event()
        p = self.page

        def slow_get(url):
            if threading.current_thread() is not threading.main_thread():
                started.set()
            release.wait(3)
            return self._get(url)

        with patch.object(self.window.api, "get", side_effect=slow_get):
            try:
                p.tabs.setCurrentIndex(1)
                self.assertTrue(started.wait(2))
                self.assertTrue(p.bp_request.loading)
                self.assertFalse(p.bp_next.isEnabled())
                p.tabs.setCurrentIndex(0)
                self.assertFalse(p.bp_request.loading)
            finally:
                release.set()
                self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
        self.qt.processEvents()
        self.assertFalse(p.bp_loaded)
        self.assertEqual(p.bp_table.rowCount(), 0)
        self._open_blueprints()
        self.assertEqual(p.bp_table.rowCount(), 50)
