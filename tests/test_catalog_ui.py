"""蓝图广场的离屏交互测试，不启动 HTTP 服务。"""

import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dspm.tagging import DEFAULT_TAG_VIEWS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError:
    QApplication = None


class CatalogApi:
    def __init__(self):
        self.views = [dict(view, id=i) for i, view in enumerate(DEFAULT_TAG_VIEWS, 1)]

    def get(self, path):
        if path == "/api/tag-views":
            return {"views": self.views}
        if path.startswith("/api/facets?"):
            return {"categories": [{"name": "冶炼", "count": 3}], "products": [{"name": "铁块"}]}
        raise AssertionError(path)

    def list_blueprints(self, **params):
        self.params = params
        items = [] if params["q"] == "不存在" else [
            {"id": i, "title": "铁块生产线" * 8} for i in range(1, 4)]
        return {"items": items, "total": len(items), "page_size": params["page_size"]}


@unittest.skipUnless(QApplication, "需要 PySide6")
class CatalogPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop.app import CatalogPage

        self.api = CatalogApi()
        self.page = CatalogPage(SimpleNamespace(api=self.api, open_detail=lambda bid: None))
        self.addCleanup(self.page.close)
        self.page.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.page.resize(1120 - 204, 698)  # 最小窗口扣除侧栏和状态栏
        self.page.refresh()
        self.page.show()
        self._wait()

    def _wait(self):
        deadline = time.monotonic() + 5
        while self.page.request.loading and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(self.page.request.loading, "蓝图广场加载超时")
        self.app.processEvents()

    def test_tag_filters_keep_keyword_and_kind(self):
        page = self.page
        page.kind_buttons["factory"].click()
        self._wait()
        page.search.setText("铁块")
        page.search.returnPressed.emit()
        self._wait()
        for name, tag, excluded in (("有增产剂", "有增产剂", ""),
                                    ("无增产剂", "", "有增产剂"), ("全部标签", "", "")):
            button = next(b for b in page.view_buttons.values() if b.text() == name)
            button.click()
            self._wait()
            query = self.api.params
            self.assertEqual((query["q"], query["kind"], query["tag"], query["without_tag"]),
                             ("铁块", "factory", tag, excluded))
            self.assertTrue(button.isChecked())
            self.assertTrue(page.kind_buttons["factory"].isChecked())

    def test_reset_from_empty_results(self):
        page = self.page
        page.kind_buttons["factory"].click()
        self._wait()
        page.cat_combo.setCurrentIndex(1)
        self._wait()
        page.sort_combo.setCurrentIndex(page.sort_combo.findData("new"))
        self._wait()
        next(b for b in page.view_buttons.values() if b.text() == "有增产剂").click()
        self._wait()
        self.assertEqual(self.api.params["tag"], "有增产剂")
        page.search.setText("不存在")
        page.search.returnPressed.emit()
        self._wait()
        reset = next(b for b in page.scroll.widget().findChildren(QPushButton) if b.text() == "重置筛选")
        reset.click()
        self._wait()
        self.assertEqual((page.search.text(), page.cat_combo.currentData(), page.sort_combo.currentData()),
                         ("", "", "composite"))
        self.assertTrue(page.kind_buttons[""].isChecked())
        self.assertTrue(page.view_buttons[None].isChecked())
        for key in ("q", "kind", "category_path", "tag", "without_tag"):
            self.assertEqual(self.api.params[key], "", key)
        self.assertIn("共 3 张", page.page_lbl.text())

    def test_failed_search_can_retry_without_losing_filters(self):
        from dspm.desktop.api import ApiError
        from dspm.desktop.widgets import BlueprintCard

        page = self.page
        page.kind_buttons["factory"].click()
        self._wait()
        with patch.object(self.api, "list_blueprints", side_effect=ApiError("服务暂不可用")):
            page.search.setText("铁块")
            page.search.returnPressed.emit()
            self._wait()
        host = page.scroll.widget()
        self.assertTrue(page.scroll.isEnabled())
        self.assertFalse(host.findChildren(BlueprintCard))
        self.assertIn("服务暂不可用", [label.text() for label in host.findChildren(QLabel)])
        retry = next(b for b in host.findChildren(QPushButton) if b.text() == "重新加载")
        retry.click()
        self._wait()
        self.assertEqual((self.api.params["q"], self.api.params["kind"]), ("铁块", "factory"))
        self.assertIn("共 3 张", page.page_lbl.text())
        self.assertEqual(len(page.scroll.widget().findChildren(BlueprintCard)), 3)

    def test_long_custom_tags_fit_small_window(self):
        self.api.views = [
            {"id": i, "name": f"自定义高级组合标签{i}", "criteria": {"tag": "新手"}}
            for i in range(1, 9)]
        self.page.refresh()
        self._wait()
        self.assertEqual(self.page.width(), 1120 - 204)
        for view in self.api.views:
            button = self.page.view_buttons[view["id"]]
            self.assertTrue(button.isVisible())
            self.assertEqual(button.toolTip(), view["name"])

    def test_three_columns_fit_small_window(self):
        from dspm.desktop.widgets import BlueprintCard

        self.assertEqual(self.page.width(), 1120 - 204)
        self.assertEqual(self.page.scroll.horizontalScrollBar().maximum(), 0)
        cards = self.page.scroll.widget().findChildren(BlueprintCard)
        self.assertEqual(len(cards), 3)
        self.assertEqual(len({c.y() for c in cards}), 1)
        for card in cards:
            self.assertTrue(self.page.scroll.viewport().rect().contains(card.geometry()))

    def test_wide_filter_controls_wrap_and_return_to_one_row(self):
        page = self.page
        # 在任意平台放大按钮的原生尺寸提示，模拟 Windows 字体与样式差异。
        page.setStyleSheet("QFrame#kindSwitch QPushButton { min-width: 80px; }")
        page.stats_lbl.setStyleSheet("font-size: 22px;")
        kind = page.kind_buttons["factory"]
        reset = next(b for b in page.findChildren(QPushButton) if b.text() == "全部重置")
        filters = (page.cat_combo, page.ver_combo, page.product_combo, page.sort_combo, reset)

        def bounds(widget):
            return widget.rect().translated(widget.mapTo(page, widget.rect().topLeft()))

        for width in (916, 1250, 916):
            page.resize(width, 698)
            self.app.processEvents()
            self.app.processEvents()
            self.assertEqual(page.width(), width)
            self.assertEqual(page.scroll.horizontalScrollBar().maximum(), 0)
            for widget in (*page.kind_buttons.values(), *filters):
                self.assertTrue(widget.isVisible())
                self.assertTrue(page.rect().contains(bounds(widget)))
            self.assertLess(bounds(page.stats_lbl).right(), bounds(page.search).left())
            self.assertLess(bounds(page.cat_combo).bottom(), bounds(page.view_buttons[None]).top())
            if width == 916:
                self.assertLess(bounds(kind).bottom(), bounds(page.cat_combo).top())
            else:
                self.assertTrue(bounds(kind).top() <= bounds(page.cat_combo).center().y()
                                <= bounds(kind).bottom())
        kind.click()
        self._wait()
        self.assertEqual(self.api.params["kind"], "factory")
        reset.click()
        self._wait()
        self.assertEqual(self.api.params["kind"], "")
