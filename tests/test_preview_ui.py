"""离屏验证蓝图预览入口、缩放平移、全屏与退出。"""

import base64
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
    from PySide6.QtGui import QPixmap, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class PreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import preview
        from dspm.desktop.theme import apply_theme

        cls.ui = preview
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_original_image_fallback_and_missing_assets(self):
        path = self.ui.asset_path("defaults/dyson_sphere.png")
        data = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
        uploaded = self.ui.PreviewButton({"kind": "factory", "preview": data})
        self.assertEqual(uploaded.image.size(), QPixmap(str(path)).size())
        self.assertIn("蓝图预览", uploaded.caption)
        fallback = self.ui.PreviewButton({"kind": "mecha", "preview": "data:image/png;base64,!bad!"})
        self.assertIn("默认封面", fallback.caption)
        self.assertTrue(fallback.isEnabled())
        with patch.object(self.ui, "asset_path", return_value=Path("missing-cover.png")):
            missing = self.ui.PreviewButton({})
        self.assertFalse(missing.isEnabled())
        self.assertEqual(missing.text(), "暂无预览图")

    def test_owner_actions_fit_small_detail_page_for_all_kinds(self):
        from dspm.desktop.app import MainWindow

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        api = Mock()
        api.me.return_value = {"user": {"id": 7, "level": 5, "username": "author"}}
        local = {"enabled": True, "location": {"blueprint_dir": str(Path(tmp.name) / ("我的蓝图库" * 6))}}
        api.get.side_effect = lambda path: local if path == "/api/local/status" else {"views": []}
        api.list_blueprints.return_value = {"total": 0, "items": [], "page_size": 15}
        win = MainWindow(api, Mock(), tmp.name)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.announcement.stop()
        win.setAttribute(Qt.WA_DontShowOnScreen, True)
        win.resize(1120, 720)
        win.show()
        detail = win.detail_page
        for bid, kind in enumerate(("factory", "dyson_sphere", "mecha"), 1):
            with self.subTest(kind=kind):
                api.blueprint.return_value = {
                    "id": bid, "kind": kind, "author_id": 7, "uploader_id": 7,
                    "author_name": "星际工程师" * 4, "author_sponsor_active": True,
                    "title": "赤道物流循环分拣与极地枢纽通用版" * 5,
                    "tags_list": [f"自动化生产与物流运输长标签{i}" for i in range(8)],
                    "subscribed": True, "my_rated": True, "my_rating": 4,
                    "rating_count": 42, "avg_rating": 4.64, "latest_version_id": 17,
                }
                win.open_detail(bid)
                deadline = time.monotonic() + 5
                while detail.request.loading or win.catalog_page.request.loading:
                    if time.monotonic() > deadline:
                        self.fail("详情页加载超时")
                    QTest.qWait(5)
                self.app.processEvents()
                self.assertEqual(win.size(), QSize(1120, 720))
                self.assertEqual(detail.scroll.horizontalScrollBar().maximum(), 0)
                viewport = detail.scroll.viewport()
                buttons = {b.text(): b for b in detail.scroll.widget().findChildren(QPushButton)}
                for name in ("✓ 已订阅（点击取消）", "另存为…"):
                    control = buttons[name]
                    self.assertTrue(control.isVisible() and control.isEnabled())
                    bounds = QRect(control.mapTo(viewport, QPoint()), control.size())
                    self.assertTrue(viewport.rect().contains(bounds), (name, bounds))
                for name in ("编辑蓝图", "换预览图…", "重新上传新版…", "查看大图", "取消评分", "立即同步订阅"):
                    self.assertIn(name, buttons)
                self.assertEqual("复制蓝图码" in buttons, kind != "mecha")
                self.assertEqual("在游戏里应用" in buttons, kind == "dyson_sphere")
                self.assertEqual("每分钟" in buttons, kind == "factory")

    def viewer(self):
        button = self.ui.PreviewButton({"title": "环线物流" * 18})
        self.addCleanup(button.deleteLater)
        button.click()
        dialog = button.findChild(self.ui.PreviewDialog)
        self.assertIsNotNone(dialog)
        dialog.resize(450, 370)
        self.app.processEvents()
        return dialog

    def test_fit_actual_pixels_and_zoom_buttons(self):
        dialog = self.viewer()
        view = dialog.view
        controls = {b.text(): b for b in dialog.findChildren(QPushButton)}
        self.assertEqual(dialog.width(), 450)
        self.assertTrue(dialog.fit.isChecked())
        self.assertEqual(view.horizontalScrollBar().maximum(), 0)
        self.assertEqual(view.verticalScrollBar().maximum(), 0)
        controls["1:1"].click()
        self.assertAlmostEqual(view.transform().m11() * view.viewport().devicePixelRatioF(), 1.0)
        self.assertEqual(dialog.percent.text(), "100%")
        controls["+"].click()
        self.assertGreater(view.zoom, 1.0)
        controls["−"].click()
        self.assertAlmostEqual(view.zoom, 1.0)
        dialog.fit.click()
        before = view.zoom
        dialog.resize(660, 510)
        self.app.processEvents()
        self.assertGreater(view.zoom, before)
        self.assertEqual(view.transform().m11(), view.transform().m22())
        dialog.close()

    def test_wheel_keeps_point_under_cursor_and_drag_pans(self):
        dialog = self.viewer()
        view = dialog.view
        viewport = view.viewport()
        view.set_zoom(2.0 * viewport.devicePixelRatioF())
        start = QPoint(145, 105)
        before = view.mapToScene(start)
        wheel = QWheelEvent(QPointF(start), QPointF(viewport.mapToGlobal(start)), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(viewport, wheel)
        self.assertGreater(view.transform().m11(), 2.0)
        self.assertLess((view.mapToScene(start) - before).manhattanLength(), 1.0)
        end = start - QPoint(60, 40)
        QTest.mousePress(viewport, Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(viewport, end)
        QTest.mouseRelease(viewport, Qt.LeftButton, Qt.NoModifier, end)
        self.assertLess((view.mapToScene(end) - before).manhattanLength(), 1.0)
        dialog.close()

    def test_escape_leaves_fullscreen_then_closes_viewer(self):
        dialog = self.viewer()
        dialog.full.click()
        self.assertTrue(dialog.isFullScreen())
        QTest.keyClick(dialog.view, Qt.Key_Escape)
        self.assertFalse(dialog.isFullScreen())
        self.assertTrue(dialog.isVisible())
        QTest.keyClick(dialog.view, Qt.Key_Escape)
        self.assertFalse(dialog.isVisible())
