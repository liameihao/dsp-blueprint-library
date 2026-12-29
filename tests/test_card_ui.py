"""离屏检查共用蓝图卡片，无需启动服务。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class BlueprintCardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self, **fields):
        from dspm.desktop.widgets import BlueprintCard

        card = BlueprintCard({"id": 42, **fields})
        card.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.addCleanup(card.close)
        card.resize(265, card.height())
        card.show()
        self.app.processEvents()
        return card

    def test_keyboard_and_mouse_open_detail(self):
        card = self.card()
        selected = []
        card.clicked.connect(selected.append)
        self.assertTrue(card.focusPolicy() & Qt.TabFocus)
        for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape):
            QTest.keyClick(card, key)
        QTest.mouseClick(card, Qt.RightButton)
        QTest.mouseClick(card, Qt.LeftButton)
        self.assertEqual(selected, [42] * 4)

    def test_narrow_title_and_free_subscription(self):
        title = "<b>极地物流枢纽与赤道环线自动分拣蓝图</b>"
        card = self.card(title=title, price=0, subscribed=True, preview="data:image/png;base64,!bad!")
        labels = card.findChildren(QLabel)
        self.assertIn("免费", [label.text() for label in labels])
        self.assertTrue(any("已订阅" in label.text() for label in labels))
        heading = next(label for label in labels if label.accessibleName() == title)
        self.assertEqual(heading.textFormat(), Qt.PlainText)
        self.assertTrue(heading.text().endswith("…"))
        self.assertEqual(card.width(), 265)
        card.resize(heading.fontMetrics().horizontalAdvance(title) + 180, card.height())
        self.app.processEvents()
        self.assertEqual(heading.text(), title)
