"""在临时库中点击商城，并检查头像和封面的实际绘制结果。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dspm import server
from dspm.store import Store

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QScrollArea
except ImportError:
    QApplication = None


class LocalShop:
    """调用真实接口函数，完全不启动 HTTP 或游戏。"""

    def __init__(self, directory):
        self.store = Store(Path(directory) / "装扮.db")
        self.store.ensure_shop_items()
        uid = self.store.create_user("pilot", "unused", "星港领航员")
        self.store.add_points(uid, 100)
        self.user = server.public_user(self.store.get_user(uid))
        self.api = self
        self.statusBar = Mock()

    def get(self, path):
        if path != "/api/shop":
            raise AssertionError(path)
        return server.api_shop(self, {"user": self.user})

    def post(self, path, body):
        call = {"/api/shop/buy": server.api_shop_buy, "/api/shop/equip": server.api_shop_equip}[path]
        return call(self, {"user": self.user, "body": body})

    def set_user(self, user):
        self.user = user


@unittest.skipUnless(QApplication, "需要 PySide6")
class CosmeticsUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_vector_art_and_public_rendering(self):
        from dspm.desktop.cosmetics import _ART, _renderer, profile_name, title_badge
        from dspm.desktop.widgets import _CardCover, make_avatar_pixmap

        for code in _ART:
            self.assertTrue(_renderer(code).isValid(), code)
        for size in (42, 144):
            def image(frame):
                return make_avatar_pixmap({"equipped": {"avatar_frame": frame}}, size).toImage()

            self.assertEqual(image("future_frame"), image(""))
            self.assertNotEqual(image("frame_orbit"), image(""))
            self.assertNotEqual(image("frame_bolt"), image("frame_orbit"))

        def cover(code):
            widget = _CardCover({"author_blueprint_border": code}, "factory", None)
            self.addCleanup(widget.deleteLater)
            widget.resize(300, 132)
            return widget.grab().toImage()

        self.assertNotEqual(cover("border_aurora"), cover(""))
        self.assertNotEqual(cover("border_gold"), cover("border_aurora"))
        for invalid in (["border_gold"], {"code": "border_gold"}, 1, "unknown.svg"):
            self.assertEqual(cover(invalid), cover(""))
        user = {"display_name": "星港 & 云海", "equipped": {"title": "title_traveler",
                                                       "name_effect": "effect_aurora"}}
        badge = title_badge(user)
        self.addCleanup(badge.deleteLater)
        self.assertEqual(badge.accessibleName(), "光年旅人")
        name = profile_name(user)
        self.addCleanup(name.deleteLater)
        self.assertEqual(name.accessibleName(), user["display_name"])
        self.assertFalse(name.grab().isNull())

    def test_new_title_without_art_uses_default_color_and_no_external_icon(self):
        from dspm.desktop import cosmetics

        with patch.dict(cosmetics._TITLES, {"title_new": "星际信使"}), \
                patch.object(cosmetics, "asset_path") as path:
            badge = cosmetics.title_badge({"equipped": {"title": "title_new"}})
            self.addCleanup(badge.deleteLater)
            text = badge.findChild(QLabel)
            self.assertEqual(text.text(), "星际信使")
            self.assertIn("#e8f2ee", text.styleSheet())
            with self.assertRaises(ValueError):
                cosmetics._renderer("unknown.svg")
            path.assert_not_called()

    def test_try_on_cancel_buy_equip_and_remove(self):
        from dspm.desktop.app import WalletPage
        from dspm.desktop.widgets import _CardCover

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        window = LocalShop(temporary.name)
        with window.store.conn() as c:
            c.execute("UPDATE shop_items SET price=-1 WHERE code='title_tyson'")
        page = WalletPage(window)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.setAttribute(Qt.WA_DontShowOnScreen, True)
        page.resize(904, 680)
        page.refresh()
        page.show()
        self.app.processEvents()
        self.assertEqual(page.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)

        def click(name):
            target = page.findChild(QPushButton, name)
            self.assertIsNotNone(target, name)
            QTest.mouseClick(target, Qt.LeftButton)
            self.app.processEvents()

        click("shopPreview_title_tyson")
        self.assertFalse(page.findChild(QPushButton, "shopAction_title_tyson").isEnabled())
        click("shopPreview_border_gold")
        self.assertEqual(page.findChild(_CardCover).border, "border_gold")
        self.assertFalse(page.findChild(QPushButton, "shopAction_border_gold").isEnabled())
        click("shopEndPreview")
        self.assertFalse(page.findChild(_CardCover).border)
        self.assertFalse(page.findChild(QPushButton, "shopPreview_border_gold").isChecked())
        self.assertIsNone(page.findChild(QPushButton, "shopAction_border_gold"))
        self.assertEqual(window.user["equipped"], {})
        self.assertEqual(window.user["points"], 100)
        click("shopPreview_frame_orbit")
        self.assertFalse(page.findChild(_CardCover).border)
        self.assertEqual(window.user["equipped"], {})
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            click("shopAction_frame_orbit")
        self.assertEqual(window.store.get_wallet(window.user["id"])["points"], 100)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            click("shopAction_frame_orbit")
        self.assertEqual(window.user["points"], 40)
        self.assertEqual(window.user["equipped"], {})
        click("shopAction_frame_orbit")
        self.assertEqual(window.user["equipped"], {"avatar_frame": "frame_orbit"})
        click("shopPreview_frame_orbit")
        click("shopAction_frame_orbit")
        self.assertEqual(window.user["equipped"], {})
        self.assertEqual(window.user["points"], 40)
        self.assertIn("已收藏", page.findChild(QPushButton, "shopPreview_frame_orbit").accessibleName())
