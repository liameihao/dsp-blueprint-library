"""只读对比两份蓝图详情，所有数量差都以左侧为基准。"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..kinds import valid_kind
from ..rates import rate_text
from .theme import C_CYAN, C_GOLD, C_MUTED
from .widgets import ElidedLabel, button, chip, lbl


_UNLISTED = object()


@dataclass(frozen=True)
class _Row:
    name: str
    a: str
    b: str
    change: str
    different: bool


def _row(name, a, b, fmt=str, *, numeric=False):
    def text(value):
        if value is _UNLISTED:
            return "未列出"
        return "未记录" if value is None else fmt(value)

    if a == b:
        change = "—" if a is None else "相同"
    elif a is _UNLISTED or b is _UNLISTED:
        change = "仅 B 列出" if a is _UNLISTED else "仅 A 列出"
    elif a is None or b is None:
        change = "仅 B 有值" if a is None else "仅 A 有值"
    elif numeric:
        change = ("+" if b > a else "−") + fmt(abs(b - a))
    else:
        change = "不同"
    return _Row(name, text(a), text(b), change, a != b)


def _number(value, *, integer=False, allow_zero=False):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(n) or n < 0 or (not n and not allow_zero):
        return None
    if integer:
        return int(n) if n.is_integer() else None
    return n


def _tags(bp):
    tags = bp.get("tags_list")
    if tags is None:
        return None
    return sorted({t.strip() for t in tags if isinstance(t, str) and t.strip()})


def _rates(bp, key):
    if "非制造型蓝图" in (_tags(bp) or ()):
        return {}
    items = bp.get(key) or []
    if not items and key == "outputs" and bp.get("final_product"):
        items = [{"product": bp["final_product"], "per_minute": bp.get("per_minute")}]
    rates = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("product") or "").strip()
        if name and name != "未分类":
            # 旧库可能只有物品名、速度为 0，或同一物品出现多次。都不能推算总量。
            rates[name] = None if name in rates else _number(item.get("per_minute"))
    return rates


def _groups(pair, unit):
    def rate(n):
        return rate_text(n, unit)

    def version(bp):
        v = str(bp.get("game_version") or "").strip()
        return v if v and v != "0" else None

    def buildings(bp):
        # 未能解析建筑的蓝图以 0 和空占地占位。
        return _number(bp.get("buildings"), integer=True, allow_zero=bool(bp.get("bounds")))

    if valid_kind(pair[0].get("kind")) == "factory":
        yield "工厂规模", [
            _row("建筑数", *map(buildings, pair), lambda n: f"{n:,} 座", numeric=True),
            _row("占地", *(bp.get("bounds") or None for bp in pair)),
        ]
        for key, label in (("outputs", "产出物品"), ("inputs", "输入物料")):
            a, b = (_rates(bp, key) for bp in pair)
            yield label, [
                _row(name, a.get(name, _UNLISTED), b.get(name, _UNLISTED), rate, numeric=True)
                for name in dict.fromkeys([*a, *b])
            ]
    yield "蓝图信息", [
        _row("游戏版本", *map(version, pair)),
        _row("分类", *(bp.get("category_path") or bp.get("category") or None for bp in pair)),
        _row("标签", *map(_tags, pair), lambda tags: "  ·  ".join(tags) or "无标签"),
        _row("文件大小", *(_number(bp.get("size_bytes"), integer=True) for bp in pair),
             lambda n: f"{n:,} B", numeric=True),
        _row("使用积分", *(_number(bp.get("price"), integer=True, allow_zero=True) for bp in pair),
             lambda n: f"{n} 积分" if n else "免费", numeric=True),
    ]


def _heading(bp, letter, color):
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(14, 10, 14, 10)
    badge = lbl(letter)
    badge.setStyleSheet(f"color: {color}; font-size: 21px; font-weight: 700; padding-right: 6px;")
    layout.addWidget(badge)
    title = QVBoxLayout()
    title.setSpacing(3)
    name = ElidedLabel(bp.get("title") or "未命名蓝图")
    name.setProperty("role", "h3")
    title.addWidget(name)
    byline = ElidedLabel(f"#{bp.get('id', '—')}  ·  {bp.get('author_name') or '佚名'}")
    byline.setProperty("role", "muted")
    title.addWidget(byline)
    layout.addLayout(title, 1)
    return frame


class CompareDialog(QDialog):
    def __init__(self, left: dict, right: dict, parent=None, *, unit="min"):
        super().__init__(parent)
        self.pair = left, right
        kind = valid_kind(left.get("kind"))
        if kind != valid_kind(right.get("kind")):
            raise ValueError("请选择两张同类型蓝图。")
        self.setWindowTitle("蓝图对比")
        self.resize(QSize(960, 720).boundedTo(self.screen().availableSize() * 0.92))
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        tools = QHBoxLayout()
        tools.addWidget(lbl("蓝图对比", "h2"))
        tools.addWidget(chip(kind))
        self.summary = lbl("", "muted")
        tools.addWidget(self.summary)
        tools.addStretch()
        self.unit = QComboBox()
        self.unit.setAccessibleName("速率单位")
        self.unit.addItem("每分钟", "min")
        self.unit.addItem("每秒", "sec")
        self.unit.setCurrentIndex(int(unit == "sec"))
        self.unit.setVisible(kind == "factory" and any(
            _rates(bp, key) for bp in self.pair for key in ("inputs", "outputs")))
        tools.addWidget(self.unit)
        self.only_changed = QCheckBox("仅看不同")
        self.only_changed.setStyleSheet("QCheckBox::indicator:unchecked { border: 1px solid #557987;"
                                        "border-radius: 4px; background: #0b2029; }")
        tools.addWidget(self.only_changed)
        root.addLayout(tools)

        headings = QHBoxLayout()
        for bp, letter, color in ((left, "A", C_CYAN), (right, "B", C_GOLD)):
            headings.addWidget(_heading(bp, letter, color), 1)
        root.addLayout(headings)

        self.table = table = QTableWidget(0, 4)
        table.setMinimumSize(500, 144)
        table.setHorizontalHeaderLabels(["比较项", "蓝图 A", "蓝图 B", "变化  B − A"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setStyleSheet("""
            QTableWidget { background: #0a1d26; gridline-color: #15303a; border: 1px solid #1c3642; }
            QTableWidget::item { padding: 5px 8px; }
            QHeaderView::section:horizontal { background: #11303b; color: #b8d3d9; padding: 9px 10px; }
            QHeaderView::section:vertical { padding: 0; }
        """)
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col in (0, 3):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            header.resizeSection(col, 126)
        for col in (1, 2):
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        table.verticalHeader().hide()
        table.verticalHeader().setMinimumSectionSize(36)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        root.addWidget(table, 1)

        footer = QHBoxLayout()
        footer.addWidget(lbl("仅对两侧都有记录的数值计算增减。", "muted", wrap=True), 1)
        footer.addWidget(button("关闭", "ghost", self.accept))
        root.addLayout(footer)
        self.only_changed.toggled.connect(table.scrollToTop)
        self.only_changed.toggled.connect(self._refresh)
        self.unit.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        table = self.table
        position = table.verticalScrollBar().value()
        table.clearSpans()
        table.setRowCount(0)
        changed = 0
        for section, rows in _groups(self.pair, self.unit.currentData()):
            changed += sum(row.different for row in rows)
            if self.only_changed.isChecked():
                rows = [row for row in rows if row.different]
            if not rows:
                continue
            self._section(section)
            for row in rows:
                index = table.rowCount()
                table.insertRow(index)
                for col, value in enumerate((row.name, row.a, row.b, row.change)):
                    item = QTableWidgetItem(value)
                    if col == 3 and row.different:
                        item.setForeground(QColor(C_GOLD if value.startswith(("仅", "−")) else C_CYAN))
                        item.setBackground(QColor("#102d36"))
                    elif col == 3 or value in ("未记录", "未列出"):
                        item.setForeground(QColor(C_MUTED))
                    table.setItem(index, col, item)
        self.summary.setText(f"{changed} 项记录不同")
        if not table.rowCount():
            self._section("没有不同的记录")
        table.verticalScrollBar().setValue(position)

    def _section(self, title):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setSpan(row, 0, 1, 4)
        item = QTableWidgetItem(title)
        font = self.table.font()
        font.setBold(True)
        item.setFont(font)
        item.setForeground(QColor("#9cdace"))
        item.setBackground(QColor("#102a33"))
        self.table.setItem(row, 0, item)
