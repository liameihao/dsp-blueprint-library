"""工厂配方在投稿和编辑之间共用的行为。"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "没装 PySide6，跳过配方表单测试")
class ProductionEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from dspm.desktop.app import ProductChoiceButton
        from dspm.desktop.production import ProductionEditor

        self.window = QWidget()
        self.window.unit_pref = "sec"
        self.editor = ProductionEditor(ProductChoiceButton, self.window)
        self.addCleanup(self.window.deleteLater)

    def test_units_preserve_canonical_rate_until_edited(self):
        editor = self.editor
        recipe = {
            "inputs": [{"product": "铁块", "per_minute": 1.0}],
            "outputs": [{"product": "电路板", "per_minute": 7.123456}],
        }
        editor.load_data(recipe)
        self.assertEqual(editor.unit.currentData(), "sec")
        self.assertAlmostEqual(editor.inputs.rows[0].spin.value(), 1 / 60)
        for _ in range(8):
            editor.unit.setCurrentIndex(0)
            editor.unit.setCurrentIndex(1)
        self.assertEqual(editor.collect(), recipe)
        editor.inputs.rows[0].spin.setValue(0.125)
        editor.inputs.add.click()
        editor.inputs.rows[1].choice.set_value("铜块")
        editor.inputs.rows[1].spin.setValue(0.00000001)
        editor.unit.setCurrentIndex(0)
        self.assertEqual(editor.inputs.rows[0].spin.value(), 7.5)
        self.assertEqual(editor.inputs.rows[1].spin.value(), 0.0000006)
        self.assertEqual(editor.collect()["inputs"][0]["per_minute"], 7.5)
        self.assertEqual(editor.collect()["inputs"][1]["per_minute"], 0.0000006)
        self.assertEqual(editor.collect()["outputs"], recipe["outputs"])

    def test_non_manufacturing_preserves_draft_and_legacy_output(self):
        editor = self.editor
        events = []
        editor.non_manufacturing_changed.connect(events.append)
        editor.load_data({"final_product": "电路板", "per_minute": 120})
        editor.set_non_manufacturing(True)
        self.assertEqual(editor.collect(), {
            "inputs": [], "outputs": [], "final_product": "", "per_minute": 0.0})
        editor.set_non_manufacturing(False)
        self.assertEqual(editor.collect()["outputs"], [{"product": "电路板", "per_minute": 120}])
        editor.load_data({"tags_list": ["非制造型蓝图"]})
        self.assertTrue(editor.is_non_manufacturing())
        self.assertEqual(events, [True, False, True])

    def test_recipe_validation_and_removal(self):
        editor = self.editor
        with self.assertRaisesRegex(ValueError, "至少"):
            editor.collect()
        out = editor.outputs.rows[0]
        out.choice.set_value("电路板")
        with self.assertRaisesRegex(ValueError, "大于 0"):
            editor.collect()
        out.spin.setValue(2)
        editor.inputs.add.click()
        self.assertEqual(editor.collect()["inputs"], [])
        editor.inputs.rows[0].spin.setValue(3)
        with self.assertRaisesRegex(ValueError, "输入物料"):
            editor.collect()
        editor.inputs.rows[0].choice.set_value("铁块")
        editor.outputs.add.click()
        duplicate = editor.outputs.rows[-1]
        duplicate.choice.set_value("电路板")
        duplicate.spin.setValue(1)
        with self.assertRaisesRegex(ValueError, "重复"):
            editor.collect()
        duplicate.remove.click()
        self.assertEqual(editor.collect(), {
            "inputs": [{"product": "铁块", "per_minute": 180}],
            "outputs": [{"product": "电路板", "per_minute": 120}],
        })

    def test_row_limit_and_overflow_are_visible(self):
        editor = self.editor
        for group in (editor.inputs, editor.outputs):
            for _ in range(31):
                group.add.click()
            self.assertEqual(len(group.rows), 30)
            self.assertFalse(group.add.isEnabled())
            group.rows[-1].remove.click()
            self.assertTrue(group.add.isEnabled())
        editor.load_data({"outputs": [{"product": str(i), "per_minute": 1} for i in range(31)]})
        with self.assertRaisesRegex(ValueError, "30 行"):
            editor.collect()
        editor.outputs.rows[-1].remove.click()
        self.assertEqual(len(editor.collect()["outputs"]), 30)
