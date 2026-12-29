"""远程库的登录、目录与本机操作边界。"""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QTabWidget
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class RemoteUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import app

        cls.ui = app
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Mock(remote=True, base="https://library.example.org", allow_registration=False)
        self.api.me.return_value = {"user": None, "needs_setup": True}
        self.api.get.return_value = {}
        self.api.login.return_value = {"user": {"id": 3, "username": "reader", "level": 5}}
        backend = SimpleNamespace(remote=True, local_enabled=False, stop=self.api.close)
        self.win = self.ui.MainWindow(self.api, backend, tmp.name)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1120, 720)
        self.win.show()
        self.app.processEvents()

    def test_guest_never_uses_setup_or_reads_private_catalog(self):
        self.assertFalse(self.win.needs_setup)
        self.assertFalse(self.win.announcement.isActive())
        self.assertIn(self.api.base, self.win.windowTitle())
        self.assertIn(self.api.base, self.win.findChild(QLabel, "remoteOrigin").text())
        self.api.list_blueprints.assert_not_called()
        self.assertEqual([call.args[0] for call in self.api.get.call_args_list], ["/api/levels"])
        for allowed in (False, True):
            self.api.allow_registration = allowed
            dlg = self.ui.LoginDialog(self.win)
            self.assertEqual(dlg.findChild(QTabWidget).count(), 2 if allowed else 1)
            self.assertTrue(dlg.remember.isHidden())
            self.assertTrue(any(x.text() == self.api.base for x in dlg.findChildren(QLabel)))
            dlg.remember.setChecked(True)
            dlg.login_username.setText("reader")
            dlg.login_password.setText("example")
            dlg._do_login()
            self.api.login.assert_called_with("reader", "example", remember=False)
            dlg.deleteLater()

    def test_guest_can_sign_in_from_private_pages_without_open_registration(self):
        self.api.get.reset_mock()
        self.win.open_login = Mock()
        for key in ("arbitration", "personal"):
            self.win.show_page(key)
            self.app.processEvents()
            page = self.win.stack.currentWidget()
            prompt, = [b for b in page.findChildren(QPushButton) if b.isVisible() and b.text() == "登录"]
            prompt.click()
            self.assertFalse(any("注册" in b.text() for b in page.findChildren(QPushButton) if b.isVisible()))
        self.assertEqual(self.win.open_login.call_count, 2)
        self.api.get.assert_not_called()

    def test_remote_window_cannot_open_local_library_or_install_mod(self):
        from dspm.desktop.loading import fetch_detail

        self.win.set_user(self.api.login.return_value["user"])
        self.win.show_page("settings")
        page = self.win.settings_page
        fields = {w.accessibleName(): w.text() for w in page.findChildren(QLineEdit)}
        self.assertEqual(fields["服务器地址"], self.api.base)
        self.assertNotIn("游戏目录", fields)
        buttons = {b.text() for b in page.findChildren(QPushButton)}
        self.assertFalse(buttons & {"打开数据目录", "立即同步订阅", "保存设置"})
        self.api.get.reset_mock()
        self.api.blueprint.return_value = {"id": 1, "kind": "dyson_sphere"}
        self.assertIsNone(fetch_detail(self.api, 1)[1])
        self.win.detail_page._apply_dyson()
        self.ui._sync_library(self.win)
        self.win.open_library(self.win.data_dir)
        self.assertIsNone(self.win.next_data_dir)
        self.api.get.assert_not_called()
        self.api.post.assert_not_called()
        self.api.close.assert_not_called()
