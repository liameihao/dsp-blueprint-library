"""桌面设计预览的键盘、动效、状态与窄屏回归，不连接服务。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QAbstractAnimation, QPropertyAnimation, QSignalBlocker, QSize, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class DesignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def show_widget(self, widget, width, height):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        widget.resize(width, height)
        widget.show()
        self.app.processEvents()

    def test_sidebar_keyboard_focus_is_independent_of_current_page(self):
        from dspm.desktop.app import Sidebar

        host = QWidget()
        routes = []
        host.user = {"id": 1, "username": "demo", "level": 2,
                     "display_name": "戴森球计划工程师", "sponsor_active": True}
        host.show_page = routes.append
        host.open_admin_window = host.handle_user_button = lambda: None
        host.level_name_of = lambda user: "管理员"
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = Sidebar(host)
        layout.addWidget(bar)
        bar.refresh_user()
        bar.set_active("catalog")
        self.show_widget(host, 204, 698)
        self.assertEqual(host.size(), QSize(204, 698))
        self.assertTrue(bar.admin_btn.isVisible() and bar.sponsor_badge.isVisible())
        self.assertEqual(bar.uname.text(), host.user["display_name"])
        first, second, last = (bar.nav_buttons[key] for key in ("catalog", "personal", "settings"))
        self.assertTrue(bar._marker.isVisible())
        self.assertTrue(first.geometry().contains(bar._marker.geometry()))
        first.setFocus()
        QTest.keyClick(first, Qt.Key_Down)
        self.assertIs(host.focusWidget(), second)
        self.assertTrue(first.property("active"))
        self.assertFalse(routes)
        QTest.keyClick(second, Qt.Key_Return)
        self.assertEqual(routes, ["personal"])
        QTest.keyClick(second, Qt.Key_End)
        self.assertIs(host.focusWidget(), last)
        QTest.keyClick(last, Qt.Key_Home)
        self.assertIs(host.focusWidget(), first)
        with patch.dict(os.environ, DSPM_REDUCE_MOTION="1"):
            bar.set_active("personal")
            self.assertEqual(bar._motion.state(), QAbstractAnimation.Stopped)
            self.assertTrue(second.geometry().contains(bar._marker.geometry()))
            self.assertEqual(second.accessibleDescription(), "当前页面")
            self.assertFalse(first.accessibleDescription())

    def test_rating_animation_keeps_click_target_and_supports_reduced_motion(self):
        from dspm.desktop.app import DetailPage

        button = QPushButton()
        button.setIconSize(QSize(30, 30))
        self.show_widget(button, 36, 36)
        page = SimpleNamespace(_egg_btn=button)
        original = button.geometry()
        with patch.dict(os.environ, DSPM_REDUCE_MOTION="1"):
            DetailPage._egg_animation(page)
            self.assertIsNone(button.findChild(QPropertyAnimation))
        with patch("dspm.desktop.app.reduced_motion", return_value=False):
            DetailPage._egg_animation(page)
            animation = button.findChild(QPropertyAnimation)
            self.assertIsNotNone(animation)
            animation.setCurrentTime(animation.duration() // 3)
            self.assertEqual(button.geometry(), original)
            self.assertLess(button.iconSize().width(), 30)
            animation.setCurrentTime(animation.duration())
            self.assertEqual(button.iconSize(), QSize(30, 30))

    def test_catalog_status_and_retry_with_literal_failure(self):
        from dspm.desktop.app import CatalogPage

        api = SimpleNamespace(
            get=lambda path: {"views": []} if path == "/api/tag-views" else {},
            list_blueprints=lambda **kw: {"total": 1, "page_size": 15, "items": [{"id": 1}]},
        )
        page = CatalogPage(SimpleNamespace(api=api, open_detail=lambda bid: None))
        self.show_widget(page, 916, 698)
        hint = page.search.findChild(QLabel, "searchShortcut")
        self.assertTrue(hint.text())
        with QSignalBlocker(page.search):
            page.search.setText("铁块")
        self.assertFalse(hint.isVisible())
        pending = []
        with patch.object(page.request, "start", pending.append):
            page.refresh()
            self.assertEqual(page.page_lbl.property("state"), "busy")
            self.assertFalse(page.scroll.isEnabled())
            message = "<b>服务不可用</b>"
            page.request.failed.emit(message)
            self.app.processEvents()
            self.assertEqual(page.page_lbl.property("state"), "error")
            host = page.scroll.widget()
            detail = next(w for w in host.findChildren(QLabel) if w.text() == message)
            self.assertEqual(detail.textFormat(), Qt.PlainText)
            retry = next(w for w in host.findChildren(QPushButton) if w.text() == "重新加载")
            self.assertTrue(retry.isVisible() and retry.isEnabled())
            retry.click()
            self.assertEqual(len(pending), 2)
            self.assertEqual(page.page_lbl.property("state"), "busy")
            page.request.loaded.emit(pending[-1]())
        self.app.processEvents()
        self.assertEqual(page.page_lbl.property("state"), "ready")
        self.assertEqual(page.page_lbl.accessibleName(), page.page_lbl.text())
        self.assertEqual(page.search.text(), "铁块")
        self.assertEqual(page.width(), 916)
        self.assertEqual(page.scroll.horizontalScrollBar().maximum(), 0)

    def test_long_card_metadata_stays_in_its_row_at_265_pixels(self):
        from dspm.desktop.widgets import BlueprintCard

        card = BlueprintCard({
            "id": 1, "title": "赤道自动分拣线" * 10, "price": 100, "kind": "factory",
            "author_name": "星际物流设计师" * 5, "author_sponsor_active": True,
            "rating_count": 9_876_543, "avg_rating": 4.9, "use_count": 345_678_912,
            "buildings": 123_456,
        })
        self.show_widget(card, 265, 248)
        self.assertEqual(card.size(), QSize(265, 248))
        for left, right in (("blueprintTitle", "blueprintPrice"), ("blueprintRating", "blueprintUsage")):
            a, b = (card.findChild(QLabel, name) for name in (left, right))
            self.assertTrue(card.rect().contains(a.geometry()))
            self.assertTrue(card.rect().contains(b.geometry()))
            self.assertLess(a.geometry().right(), b.x())
        self.assertIn("345678912", card.accessibleDescription())
        self.assertIn("123456", card.findChild(QLabel, "blueprintUsage").toolTip())
