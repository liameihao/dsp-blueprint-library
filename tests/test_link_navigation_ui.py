"""通过真实鼠标事件检查链接目标。Qt 在进程内接收外链，不启动浏览器或文件管理器。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_navigation_ui import NavigationApi

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QObject, QPoint, Qt, QTimer, QUrl, Slot
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QScrollArea
except ImportError:
    QApplication = None


class LinkApi(NavigationApi):
    uid = "123456789012345"
    subscribed = True

    def blueprint(self, bid):
        return dict(super().blueprint(bid), latest_version_id=8 if bid == 7 else None)

    def get(self, path):
        def user(i):
            return {"id": i, "username": f"u{i}", "display_name": f"测试用户 {i}",
                    "bilibili_uid": self.uid if i == 1 else str(70000 + i)}

        if path.endswith("/following"):
            return {"users": [user(2), user(3)]}
        if path.endswith("/followers"):
            return {"users": [user(4)]}
        if path.startswith("/api/users/"):
            return {"user": user(int(path.split("/")[-1])), "blueprints": [self.blueprint(7)]}
        if path.startswith("/api/sponsors?"):
            return {"sponsors": [user(3), user(2)]}
        case = {"id": 11, "blueprint_id": 7, "blueprint_title": "物流枢纽 7",
                "new_blueprint_id": 8, "arbitration_id": 11}
        if path == "/api/my/feedback":
            return {"authored": [case], "reported": [dict(case, blueprint_id=9,
                                                          blueprint_title="物流枢纽 9", new_blueprint_id=10)]}
        if path == "/api/arbitration":
            return {"cases": [case]}
        if path == "/api/me/subscriptions":
            return {"items": [self.blueprint(9)] if self.subscribed else []}
        return super().get(path)


@unittest.skipUnless(QApplication, "需要 PySide6")
class LinkNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop import app

        class Receiver(QObject):
            @Slot(QUrl)
            def receive(_, url):
                self.urls.append(QUrl(url))

        self.urls = []
        self.receiver = Receiver()
        for scheme in ("https", "file"):
            QDesktopServices.setUrlHandler(scheme, self.receiver, "receive")
            self.addCleanup(QDesktopServices.unsetUrlHandler, scheme)
        self.native = self.mock(app.os, "startfile", create=True, side_effect=OSError("无系统关联"))
        self.browser = self.mock(app.webbrowser, "open", return_value=False)
        self.message = self.mock(QMessageBox, "information", return_value=QMessageBox.Ok)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.win = app.MainWindow(LinkApi(), SimpleNamespace(stop=lambda: None), tmp.name)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.win.resize(1120, 720)
        self.win.show()
        self.wait()

    def mock(self, obj, name, **kwargs):
        ctx = patch.object(obj, name, **kwargs)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def wait(self):
        from dspm.desktop.tasks import LatestRequest

        deadline = time.monotonic() + 5
        while any(req.loading for req in self.win.findChildren(LatestRequest)):
            if time.monotonic() > deadline:
                self.fail(f"{self.win.current_key} 页面未就绪")
            QTest.qWait(5)
        self.app.processEvents()

    def click(self, target, index=0, root=None):
        if isinstance(target, str):
            buttons = [b for b in (root or self.win).findChildren(QPushButton)
                       if b.isVisible() and b.text() == target]
            self.assertGreater(len(buttons), index, target)
            target = buttons[index]
        parent = target.parentWidget()
        while parent:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(target)
            parent = parent.parentWidget()
        self.app.processEvents()
        self.assertTrue(target.isEnabled() and target.isVisible())
        pos = target.rect().center()
        if target.property("variant") == "link":
            pos = QPoint(12, pos.y())  # 靠近链接文字，避免仅验证大按钮中央的空白区域
        top = target.window()
        point = target.mapTo(top, pos)
        hit = top.childAt(point)
        self.assertTrue(hit is target or (hit and target.isAncestorOf(hit)))
        QTest.mouseClick(hit, Qt.LeftButton, pos=hit.mapFrom(top, point))
        self.wait()

    def tab(self, index):
        bar = self.win.profile_page.scroll.widget().tabBar()
        QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(index).center())
        self.wait()
        self.assertEqual(bar.currentIndex(), index)

    def check_profile(self, uid):
        page = self.win.profile_page
        self.assertIs(self.win.stack.currentWidget(), page)
        self.assertEqual(page.uid, uid)
        if uid == 1:
            self.assertEqual(page.scroll.widget().currentIndex(), 0)
        self.assertIn(f"测试用户 {uid}", [w.text() for w in page.findChildren(QLabel) if w.isVisible()])

    def check_detail(self, bid):
        page = self.win.detail_page
        self.assertIs(self.win.stack.currentWidget(), page)
        self.assertEqual(page.bp_id, bid)
        self.assertIn(f"物流枢纽 {bid}", [w.text() for w in page.findChildren(QLabel) if w.isVisible()])

    def test_settings_opens_overview_even_from_another_profile_tab(self):
        self.click("个人主页")
        self.tab(5)
        self.click("打开设置（蓝图库备份与恢复）")
        self.assertIs(self.win.stack.currentWidget(), self.win.settings_page)
        self.click("我的个人主页 →")
        self.check_profile(1)
        self.click(self.win.profile_page.back_button)
        self.assertIs(self.win.stack.currentWidget(), self.win.settings_page)
        self.click("我的个人主页 →")
        self.click("去设置里编辑资料 / B站 UID")
        self.assertIs(self.win.stack.currentWidget(), self.win.settings_page)
        self.click("打开数据目录")
        url, = self.urls
        self.assertTrue(url.isLocalFile())
        self.assertEqual(Path(url.toLocalFile()).resolve(), self.win.data_dir.resolve())

    def test_profile_card_author_and_new_version(self):
        from dspm.desktop.widgets import BlueprintCard

        self.click("个人主页")
        self.click(self.win.profile_page.scroll.widget().findChild(BlueprintCard))
        self.check_detail(7)
        self.click("查看作者主页")
        self.check_profile(2)
        self.click("B站主页：space.bilibili.com/70002 ↗")
        self.assertEqual([url.toString() for url in self.urls], ["https://space.bilibili.com/70002"])
        self.click(self.win.profile_page.back_button)
        self.check_detail(7)
        self.click("作者上传了新版本 →")
        self.check_detail(8)

    def test_upload_and_subscription_cards_and_empty_state(self):
        from dspm.desktop.widgets import BlueprintCard

        self.click("个人主页")
        for tab, bid in ((2, 1), (4, 9)):
            self.tab(tab)
            page = self.win.profile_page.scroll.widget().currentWidget()
            self.click(page.findChild(BlueprintCard))
            self.check_detail(bid)
            self.click(self.win.detail_page.back_button)
            self.assertEqual(self.win.profile_page.scroll.widget().currentIndex(), tab)
        self.win.api.subscribed = False
        self.tab(0)
        self.tab(4)
        self.click("去蓝图广场")
        self.assertIs(self.win.stack.currentWidget(), self.win.catalog_page)
        self.assertTrue(self.win.catalog_page.scroll.widget().findChildren(BlueprintCard))

    def test_following_followers_and_sponsors_target_each_user(self):
        self.click("个人主页")
        self.tab(1)
        for index, uid in enumerate((2, 3, 4)):
            self.click("去主页 →", index)
            self.check_profile(uid)
            self.click(self.win.profile_page.back_button)
            self.assertEqual(self.win.profile_page.scroll.widget().currentIndex(), 1)
        self.click("积分商城")
        errors = []
        timer = QTimer()

        def select_sponsor():
            dialog = self.app.activeModalWidget()
            if not dialog:
                return
            timer.stop()
            try:
                self.click("去主页 →", root=dialog)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        timer.timeout.connect(select_sponsor)
        for guest, button in ((False, "查看赞助者名单 →"), (True, "赞助者名单 →")):
            if guest:
                self.win.set_user(None)
                self.click("积分商城")
            timer.start(10)
            try:
                self.click(button)
            finally:
                timer.stop()
            if errors:
                raise errors[0]
            self.check_profile(3)
            self.click(self.win.profile_page.back_button)
            self.assertIs(self.win.stack.currentWidget(), self.win.wallet_page)

    def test_feedback_and_arbitration_open_original_and_new_versions(self):
        self.click("个人主页")
        self.tab(3)
        for text, index, bid in (("《物流枢纽 7》", 0, 7), ("查看新版本", 0, 8),
                                 ("《物流枢纽 9》", 0, 9), ("查看新版本", 1, 10)):
            self.click(text, index)
            self.check_detail(bid)
            self.click(self.win.detail_page.back_button)
        self.click("查看裁决")
        self.assertIs(self.win.stack.currentWidget(), self.win.arbitration_page)
        self.click("查看被举报的蓝图")
        self.check_detail(7)
        self.click(self.win.detail_page.back_button)
        self.click("查看作者的新版本")
        self.check_detail(8)

    def test_bili_url_and_copy_use_same_uid_without_double_open(self):
        self.click("个人主页")
        url = "https://space.bilibili.com/" + self.win.api.uid
        self.click(f"B站主页：space.bilibili.com/{self.win.api.uid} ↗")
        with patch.object(QApplication, "clipboard") as clipboard:
            self.click("复制链接")
        clipboard.return_value.setText.assert_called_once_with(url)
        self.assertEqual([u.toString() for u in self.urls], [url])
        self.browser.assert_not_called()
        self.message.assert_not_called()

    def test_invalid_uid_never_creates_a_link(self):
        for uid in ("", "0", "12/34", "1234567890123456", "https://invalid.example"):
            self.win.api.uid = uid
            self.click("个人主页")
            self.check_profile(1)
            self.assertFalse(any("bilibili.com" in b.text() or b.text() == "复制链接"
                                 for b in self.win.profile_page.findChildren(QPushButton) if b.isVisible()))
        self.assertEqual(self.urls, [])
        self.native.assert_not_called()
        self.browser.assert_not_called()

    def test_native_acceptance_skips_all_other_openers(self):
        from dspm.desktop import app

        self.win.api.uid = "１２３"
        self.click("个人主页")
        self.native.side_effect = None
        with patch.object(app, "os", SimpleNamespace(name="nt", startfile=self.native)):
            self.click("B站主页：space.bilibili.com/123 ↗")
        self.native.assert_called_once_with("https://space.bilibili.com/123")
        self.assertEqual(self.urls, [])
        self.browser.assert_not_called()
        self.message.assert_not_called()

    def test_windows_fallback_never_issues_second_native_request(self):
        from dspm.desktop import app

        self.click("个人主页")
        fake_os = SimpleNamespace(name="nt", startfile=self.native)
        with patch.object(app, "os", fake_os), patch.object(QDesktopServices, "openUrl", return_value=False):
            self.click(f"B站主页：space.bilibili.com/{self.win.api.uid} ↗")
        url = "https://space.bilibili.com/" + self.win.api.uid
        self.native.assert_called_once_with(url)
        self.browser.assert_not_called()
        self.message.assert_called_once()
        self.assertIn(url, self.message.call_args.args[2])

    def test_non_windows_browser_fallback_and_failed_directory_open(self):
        from dspm.desktop import app

        self.click("个人主页")
        self.browser.return_value = True
        with patch.object(app, "os", SimpleNamespace(name="posix")), \
                patch.object(QDesktopServices, "openUrl", return_value=False):
            self.click(f"B站主页：space.bilibili.com/{self.win.api.uid} ↗")
        self.browser.assert_called_once_with("https://space.bilibili.com/" + self.win.api.uid)
        self.message.assert_not_called()
        self.click("设置")
        with patch.object(QDesktopServices, "openUrl", return_value=False):
            self.click("打开数据目录")
        self.message.assert_called_once()
        self.assertIn(str(self.win.data_dir), self.message.call_args.args[2])
