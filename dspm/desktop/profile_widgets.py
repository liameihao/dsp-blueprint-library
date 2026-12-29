"""个人主页的姓名、关系入口与统计数据。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout

from .widgets import ElidedLabel, button, lbl, sponsor_name_html


class ProfileName(ElidedLabel):
    """先按原始昵称计算省略位置，再转义成富文本，保留旁边的称号。"""

    def __init__(self, name: str):
        super().__init__(name)
        self.setTextFormat(Qt.RichText)
        self.setStyleSheet("font-size: 23px; font-weight: 700;")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setMinimumWidth(1)

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(self.fontMetrics().horizontalAdvance(self.full_text) + 2)
        return size

    def _elide(self):
        text = self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, self.width())
        self.setText(sponsor_name_html(text, False))


def _count(value: int, digits: int = 5) -> str:
    """常见数值完整展示，超宽数值的精确值保留在提示和可访问名称中。"""
    if abs(value) < 10**digits:
        return f"{value:,}"
    if abs(value) >= 10**15:
        return f"{value:.1e}"
    for scale, unit in ((10**12, "万亿"), (10**8, "亿"), (10**4, "万")):
        if abs(value) >= scale:
            n = value / scale
            return (f"{n:.0f}" if abs(n) >= 100 else f"{n:.1f}".removesuffix(".0")) + unit
    return str(value)


def connection_tile(title, count, name, action):
    """本人主页为整块按钮，访客主页只显示公开人数。"""
    full = f"{title} {count} 人"
    if action:
        tile = button("", on_click=action)
        tile.setObjectName(name)
        tile.setFocusPolicy(Qt.StrongFocus)
        tile.setAccessibleDescription(f"查看我的{title}列表")
        tile.setStyleSheet("""
            QPushButton { background: #10333c; border: 1px solid #29515a; border-radius: 10px; padding: 0; }
            QPushButton:hover { background: #16424a; border-color: #4e928e; }
            QPushButton:focus { border: 2px solid #74d8c7; }
            QPushButton:pressed { background: #1c5156; }
        """)
    else:
        tile = QFrame()
    tile.setAccessibleName(full)
    tile.setToolTip(full)
    tile.setMinimumSize(100, 66)
    tile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    layout = QVBoxLayout(tile)
    layout.setContentsMargins(12, 7, 12, 7)
    layout.setSpacing(1)
    top = QHBoxLayout()
    label = lbl(title, "muted")
    label.setAttribute(Qt.WA_TransparentForMouseEvents)
    top.addWidget(label)
    top.addStretch()
    if action:
        arrow = lbl("→")
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        arrow.setStyleSheet("color: #74d8c7; font-weight: 600;")
        top.addWidget(arrow)
    layout.addLayout(top)
    number = ElidedLabel(_count(count))
    number.setAttribute(Qt.WA_TransparentForMouseEvents)
    number.setStyleSheet("font-size: 20px; font-weight: 600;")
    layout.addWidget(number)
    return tile


def profile_stat(title, value, *, rating_count=None):
    box = QFrame()
    box.setProperty("card", True)
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(14, 9, 14, 10)
    layout.setSpacing(3)
    caption = QHBoxLayout()
    caption.addWidget(lbl(title, "muted"))
    if rating_count:
        count = ElidedLabel(f"{_count(rating_count)} 人")
        count.setProperty("role", "muted")
        count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        count.setToolTip(f"{rating_count} 人评分")
        caption.addWidget(count, 1)
    layout.addLayout(caption)
    if rating_count is None:
        text = _count(value, digits=8)
    else:
        text = f"★ {value}" if value is not None else "暂无评分"
    number = ElidedLabel(text)
    if value is None:
        number.setStyleSheet("font-size: 15px; color: #9cb5be;")
    else:
        color = "#e7bb7b" if rating_count is not None else "#e8f2ee"
        number.setStyleSheet(f"font-size: 20px; font-weight: 600; color: {color};")
    number.setAccessibleName(f"{title} {value if value is not None else text}")
    number.setToolTip(str(value) if value is not None else text)
    layout.addWidget(number)
    return box
