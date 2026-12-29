"""离屏验证侧栏身份标记及昵称输入，避免读写真实用户数据。"""

import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication, QInputDialog, QLineEdit, QMessageBox, QTableWidget, QVBoxLayout, QWidget,
    )
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class NicknameUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.win = QWidget()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.needs_setup = False
        self.win.user = {"id": 1, "username": "long_account", "level": 2,
                         "display_name": "戴森球计划工程师", "sponsor_active": True}
        self.win.api = Mock()
        self.win.set_user = Mock()
        self.win.statusBar = Mock()
        self.win.open_admin_window = Mock()
        self.win.handle_user_button = Mock()
        self.win.level_name_of = Mock(return_value="管理员")

    def test_badge_below_eight_character_name_fits_and_clears_on_switch(self):
        from dspm.desktop.app import Sidebar

        bar = Sidebar(self.win)
        layout = QVBoxLayout(self.win)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(bar)
        self.win.resize(204, 720)
        bar.refresh_user()
        self.win.show()
        self.app.processEvents()
        badge = bar.sponsor_badge
        self.assertEqual(bar.uname.text(), self.win.user["display_name"])
        self.assertTrue(badge.isVisible())
        self.assertIn("星冕赞助者", badge.text())
        self.assertGreater(badge.y(), bar.uname.geometry().bottom())
        self.assertGreater(bar.urole.y(), badge.geometry().bottom())
        self.assertGreaterEqual(badge.width(), badge.sizeHint().width())
        self.assertTrue(bar.contentsRect().contains(badge.geometry()))
        self.win.user = dict(self.win.user, sponsor_active=False, display_name="很长的旧昵称" * 4)
        bar.refresh_user()
        self.app.processEvents()
        self.assertFalse(badge.isVisible())
        self.assertIn(self.win.user["display_name"], bar.uname.toolTip())
        self.win.user = None
        bar.refresh_user()
        self.assertFalse(badge.isVisible())
        self.assertEqual(bar.uname.text(), "未登录")
        self.assertFalse(bar.uname.toolTip())

    def test_setup_and_register_reject_nine_but_accept_eight_emoji(self):
        from dspm.desktop.app import LoginDialog

        for setup in (True, False):
            self.win.needs_setup = setup
            dlg = LoginDialog(self.win)
            if setup:
                dlg.setup_username.setText("long_account")
                field, submit, call = dlg.setup_display, dlg._do_setup, self.win.api.setup_admin
            else:
                dlg.reg_username.setText("long_account")
                field, submit, call = dlg.reg_display, dlg._do_register, self.win.api.register
            call.return_value = {"user": self.win.user}
            field.setText("🌌" * 9)
            submit()
            call.assert_not_called()
            self.assertIn("昵称", dlg.err.text())
            self.assertEqual(field.text(), "🌌" * 9)
            field.setText("🌌" * 8)
            submit()
            call.assert_called_once_with("long_account", "🌌" * 8, "")

    def test_profile_preserves_legacy_name_when_only_saving_signature(self):
        from dspm.desktop.app import SettingsPage

        page = SettingsPage(self.win)
        self.addCleanup(page.deleteLater)
        page.refresh = Mock()
        self.win.user["display_name"] = "这是一个原有的长昵称"
        edit = QLineEdit(self.win.user["display_name"])
        self.win.api.post.return_value = {"user": self.win.user}
        self.win.user["bilibili_uid"] = "000"
        page._save_profile(edit, QLineEdit("签名"), QLineEdit("000"))
        self.win.api.post.assert_called_once_with("/api/account/profile", {"bio": "签名"})
        edit.setText("a" * 9)
        with patch.object(QMessageBox, "warning") as warn:
            page._save_profile(edit)
        warn.assert_called_once()
        self.assertEqual(self.win.api.post.call_count, 1)

    def test_admin_rename_never_copies_sponsor_decoration_into_name(self):
        from dspm.desktop.app import AdminPage

        page = AdminPage(self.win)
        self.addCleanup(page.deleteLater)
        page.refresh = Mock()
        tab = page._users_tab([dict(self.win.user, sponsor_since=1)])
        self.addCleanup(tab.deleteLater)
        table = tab.findChild(QTableWidget)
        table.selectRow(0)
        self.assertIn("星冕赞助者", table.item(0, 2).text())
        with patch.object(QInputDialog, "getText", return_value=("星海", True)) as ask:
            page._rename_user(table)
        self.assertEqual(ask.call_args.kwargs["text"], self.win.user["display_name"])
        self.win.api.post.assert_called_once_with("/api/admin/users/1/edit", {"display_name": "星海"})
        with patch.object(QInputDialog, "getText", side_effect=[("long_account", True), ("abcdefghi", True)]), \
                patch.object(QMessageBox, "warning") as warn:
            page._new_user()
        warn.assert_called_once()
        self.assertEqual(self.win.api.post.call_count, 1)
