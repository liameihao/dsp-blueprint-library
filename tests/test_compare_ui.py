"""离屏验证只读蓝图对比，不依赖服务器或游戏原件。"""

import os
import unittest
from copy import deepcopy

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QLabel
except ImportError:
    QApplication = None


def _rate(name, value):
    return {"product": name, "per_minute": value}


@unittest.skipUnless(QApplication, "需要 PySide6")
class CompareDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.compare import CompareDialog
        from dspm.desktop.theme import apply_theme

        cls.dialog = CompareDialog
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def show(self, a, b, unit="min"):
        d = self.dialog(a, b, unit=unit)
        self.addCleanup(d.close)
        d.setAttribute(Qt.WA_DontShowOnScreen, True)
        d.resize(560, 410)
        d.show()
        self.app.processEvents()
        return d

    @staticmethod
    def rows(d):
        t = d.table
        return {t.item(i, 0).text(): tuple(t.item(i, j).text() for j in range(1, 4))
                for i in range(t.rowCount()) if t.columnSpan(i, 0) == 1}

    def test_align_by_product_filter_and_convert_from_original_rates(self):
        a = {"buildings": 12, "bounds": "12 x 3 x 0", "inputs": [_rate("铁矿", 60), _rate("铜矿", 90)],
             "outputs": [_rate("电路板", 120), _rate("氢", 60)], "tags_list": ["黑盒", "新手"]}
        b = {"buildings": 15, "bounds": "12 x 5 x 0", "inputs": [_rate("铜矿", 90), _rate("铁矿", 120)],
             "outputs": [_rate("氢", 60), _rate("电路板", 60)], "tags_list": ["新手", "黑盒", "新手"]}
        originals = deepcopy((a, b))
        d = self.show(a, b)
        rows = self.rows(d)
        self.assertEqual(rows["建筑数"], ("12 座", "15 座", "+3 座"))
        self.assertEqual(rows["占地"][-1], "不同")
        self.assertEqual(rows["铁矿"], ("60 /分", "120 /分", "+60 /分"))
        self.assertEqual(rows["电路板"], ("120 /分", "60 /分", "−60 /分"))
        d.only_changed.click()
        d.unit.setCurrentIndex(d.unit.findData("sec"))
        self.assertEqual(set(self.rows(d)), {"建筑数", "占地", "电路板", "铁矿"})
        self.assertEqual(self.rows(d)["电路板"], ("2 /秒", "1 /秒", "−1 /秒"))
        d.unit.setCurrentIndex(d.unit.findData("min"))
        d.only_changed.click()
        self.assertEqual(self.rows(d), rows)
        self.assertEqual((a, b), originals)

    def test_missing_duplicate_and_legacy_rates_are_not_zero(self):
        a = {"buildings": 0, "bounds": "", "final_product": "铁块", "per_minute": 0,
             "inputs": [_rate("氢", 60), _rate("氢", 120), _rate("玻璃", 60), _rate("铁矿", 180)]}
        b = {"buildings": 27, "outputs": [_rate("铁块", 120)],
             "inputs": [_rate("氢", 240), _rate("铜矿", 90), _rate("铁矿", float("nan"))]}
        rows = self.rows(self.show(a, b, "sec"))
        self.assertEqual(rows["建筑数"], ("未记录", "27 座", "仅 B 有值"))
        self.assertEqual(rows["铁块"], ("未记录", "2 /秒", "仅 B 有值"))
        self.assertEqual(rows["氢"], ("未记录", "4 /秒", "仅 B 有值"))
        self.assertEqual(rows["铁矿"], ("3 /秒", "未记录", "仅 A 有值"))
        self.assertEqual(rows["玻璃"], ("1 /秒", "未列出", "仅 A 列出"))
        self.assertEqual(rows["铜矿"], ("未列出", "1.5 /秒", "仅 B 列出"))

    def test_non_factory_metadata_and_empty_difference_view(self):
        for kind in ("dyson_sphere", "mecha"):
            with self.subTest(kind=kind):
                a = {"kind": kind, "game_version": "0", "category": "分享", "price": 0,
                     "size_bytes": 21001, "outputs": [_rate("铁块", 60)]}
                b = dict(a, category_path="分享/精选", price=2, size_bytes=21002)
                d = self.show(a, b)
                self.assertFalse(d.unit.isVisible())
                rows = self.rows(d)
                self.assertNotIn("建筑数", rows)
                self.assertNotIn("铁块", rows)
                self.assertEqual(rows["游戏版本"][0], "未记录")
                self.assertEqual(rows["分类"], ("分享", "分享/精选", "不同"))
                self.assertEqual(rows["文件大小"][-1], "+1 B")
                self.assertEqual(rows["使用积分"], ("免费", "2 积分", "+2 积分"))
        bp = {"tags_list": ["非制造型蓝图"], "outputs": [_rate("铁块", 60)]}
        d = self.show(bp, dict(bp))
        self.assertFalse(d.unit.isVisible())
        self.assertNotIn("铁块", self.rows(d))
        d.only_changed.click()
        self.assertEqual(self.rows(d), {})
        self.assertIn("没有不同", d.table.item(0, 0).text())
        with self.assertRaises(ValueError):
            self.dialog(bp, {"kind": "mecha"})

    def test_narrow_window_is_read_only_and_displays_literal_text(self):
        title = "<b>物流</b>"
        a = {"title": title, "category": "<i>冶炼</i>", "outputs": [_rate(f"产物{i}", 60) for i in range(30)]}
        d = self.show(a, {"title": "超长标题" * 20})
        self.assertEqual(d.width(), 560)
        self.assertEqual(d.table.horizontalScrollBar().maximum(), 0)
        self.assertGreater(d.table.verticalScrollBar().maximum(), 0)
        self.assertEqual(d.table.editTriggers(), QAbstractItemView.NoEditTriggers)
        label = next(w for w in d.findChildren(QLabel) if w.text() == title)
        self.assertEqual(label.textFormat(), Qt.PlainText)
        self.assertEqual(self.rows(d)["分类"][0], a["category"])
