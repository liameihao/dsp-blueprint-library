"""主窗口对比流程，使用离屏界面和独立的蓝图样例。"""

import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.test_navigation_ui import NavigationApi

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None


class CompareApi(NavigationApi):
    hidden = None

    def get(self, path):
        if path in {"/api/admin/invites", "/api/admin/users", "/api/admin/reports", "/api/levels"}:
            return {path.rsplit("/", 1)[1]: []}
        if path.startswith("/api/blueprints?"):
            return {"items": [self.blueprint(1)], "total": 1, "page_size": 50}
        return super().get(path)

    def blueprint(self, bid):
        return dict(super().blueprint(bid), kind="mecha" if bid == 3 else "factory",
                    status="hidden" if bid == self.hidden else "published")


@unittest.skipUnless(QApplication, "需要 PySide6")
class CompareFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop.app import MainWindow
        from dspm.desktop.compare import CompareDialog
        from dspm.desktop.personal import CompareButton
        from dspm.desktop.widgets import BlueprintCard

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pairs = []
        dialog = patch.object(CompareDialog, "exec",
                              lambda dlg: self.pairs.append([bp["id"] for bp in dlg.pair]))
        warning = patch.object(QMessageBox, "warning")
        dialog.start()
        self.addCleanup(dialog.stop)
        self.warn = warning.start()
        self.addCleanup(warning.stop)
        self.win = MainWindow(CompareApi(), SimpleNamespace(stop=lambda: None), tmp.name)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.win.resize(1120, 720)
        self.win.show()
        self.wait_ready()
        cards = self.win.catalog_page.scroll.widget().findChildren(BlueprintCard)
        self.buttons = {card.bp["id"]: card.findChild(CompareButton) for card in cards}

    def wait_ready(self, admin=None):
        from dspm.desktop.tasks import OperationDialog

        deadline = time.monotonic() + 5
        while (self.win.catalog_page.request.loading or self.win.detail_page.request.loading
               or (admin is not None and admin.bp_request.loading)
               or any(d.running for d in self.win.findChildren(OperationDialog))):
            if time.monotonic() > deadline:
                self.fail("加载蓝图或读取对比数据超时")
            QTest.qWait(5)
        self.app.processEvents()

    def test_first_pick_blocks_other_kinds_and_same_card_cancels(self):
        self.assertIsNone(self.win.comparison.anchor)
        QTest.mouseClick(self.buttons[1], Qt.LeftButton)
        self.assertEqual(self.win.current_key, "catalog")
        self.assertEqual(self.win.comparison.anchor["id"], 1)
        self.assertTrue(self.win.comparison.isVisible())
        self.assertTrue(self.buttons[2].isEnabled())
        self.assertFalse(self.buttons[3].isEnabled())
        self.buttons[1].click()
        self.assertIsNone(self.win.comparison.anchor)
        self.assertFalse(self.win.comparison.isVisible())
        self.assertTrue(self.buttons[3].isEnabled())

    def test_catalog_to_detail_fetches_both_versions_before_comparing(self):
        self.buttons[1].click()
        self.win.open_detail(2)
        self.wait_ready()
        with patch.object(self.win.api, "blueprint", wraps=self.win.api.blueprint) as read:
            self.win.detail_page.compare_button.click()
            self.wait_ready()
        self.warn.assert_not_called()
        self.assertCountEqual(read.call_args_list, [call(1), call(2)])
        self.assertEqual(self.pairs, [[1, 2]])

    def test_clear_and_account_change_release_the_selection(self):
        self.buttons[1].click()
        self.win.comparison.clear()
        self.assertIsNone(self.win.comparison.anchor)
        self.buttons[3].click()
        self.assertEqual(self.win.comparison.anchor["id"], 3)
        self.win.set_user({"id": 2, "username": "other", "level": 5})
        self.assertIsNone(self.win.comparison.anchor)
        self.assertTrue(self.buttons[1].isEnabled())

    def test_admin_withdrawal_updates_visible_detail_and_selection(self):
        from dspm.desktop.app import AdminWindow

        self.buttons[1].click()
        self.win.open_detail(1)
        self.wait_ready()
        # Qt 6.10.2 为页面连接信号时，类上的 MagicMock 会导致进程崩溃。
        # 使用真实管理页面，只由样例 API 提供测试数据。
        self.win.user["level"] = 1
        admin = AdminWindow(self.win)
        self.addCleanup(admin.close)
        page = admin.page
        page.tabs.setCurrentIndex(page.bp_tab_index)
        self.wait_ready(page)
        self.assertEqual(page.bp_table.rowCount(), 1)
        page.bp_table.selectRow(0)
        self.win.api.hidden = 1
        result = {"blueprint": self.win.api.blueprint(1)}
        with patch.object(self.win.api, "post", create=True, return_value=result):
            page.bp_toggle.click()
            self.wait_ready()
        self.assertIsNone(self.win.comparison.anchor)
        self.assertFalse(self.win.detail_page.compare_button.isEnabled())
        self.assertFalse(self.win.detail_page.favorite_button.isEnabled())

    def test_subscription_uses_requested_state_even_if_server_already_changed(self):
        self.win.open_detail(1)
        self.wait_ready()
        with patch.object(self.win.api, "post", create=True, return_value={
                "blueprint": {"subscribed": True}}) as post:
            self.win.detail_page._toggle_subscribe()
            self.wait_ready()
        post.assert_called_once_with("/api/blueprints/1/subscribe", {"on": True}, timeout=3600)

    def test_withdrawn_first_pick_does_not_open_comparison(self):
        self.buttons[1].click()
        self.win.api.hidden = 1
        self.buttons[2].click()
        self.wait_ready()
        self.warn.assert_called_once()
        self.assertEqual(self.pairs, [])
        self.assertIsNone(self.win.comparison.anchor)

    def test_unavailable_detail_never_falls_back_to_the_old_card(self):
        from dspm.desktop.api import ApiError

        self.buttons[1].click()
        with patch.object(self.win.api, "blueprint", side_effect=ApiError("蓝图已下架", 404)):
            self.buttons[2].click()
            self.wait_ready()
        self.warn.assert_called_once()
        self.assertEqual(self.pairs, [])
        self.assertIsNone(self.win.comparison.anchor)

    def test_temporary_failure_keeps_first_selection(self):
        from dspm.desktop.api import ApiError

        self.buttons[1].click()
        with patch.object(self.win.api, "blueprint", side_effect=ApiError("网络中断", 503)):
            self.buttons[2].click()
            self.wait_ready()
        self.warn.assert_called_once()
        self.assertEqual(self.win.comparison.anchor["id"], 1)
