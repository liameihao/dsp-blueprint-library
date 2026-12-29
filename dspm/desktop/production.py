"""投稿和编辑蓝图共用的工厂配方表单。"""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget,
)

from ..rates import MAX_RECIPE_ROWS, rate_display_value, rate_to_min
from .widgets import button, lbl


class _RateSpinBox(QDoubleSpinBox):
    def textFromValue(self, value: float) -> str:
        text = f"{value:.{self.decimals()}f}".rstrip("0").rstrip(".")
        return text.replace(".", self.locale().decimalPoint())

    def wheelEvent(self, event) -> None:
        # 滚动长表单时不改变鼠标经过的产量。
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class _RateRow(QWidget):
    def __init__(self, choice_cls, window, mode, unit, product, per_minute):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        placeholder = "选择输入物品…" if mode == "input" else "选择产出物品…"
        self.choice = choice_cls(window, product, placeholder=placeholder, mode=mode)
        self.choice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.choice.setMinimumWidth(118)
        self.choice.setFixedHeight(36)
        self.choice.setStyleSheet("QPushButton { text-align: left; padding: 0 10px; }")
        layout.addWidget(self.choice, 1)
        self.spin = _RateSpinBox()
        self.spin.setFixedSize(160, 36)
        self.spin.setFocusPolicy(Qt.StrongFocus)
        self.spin.setAccessibleName("输入速度" if mode == "input" else "产出速度")
        layout.addWidget(self.spin)
        self.remove = button("×", "ghost", tip="移除此行")
        self.remove.setAccessibleName("移除此行")
        self.remove.setFixedSize(32, 36)
        self.remove.setStyleSheet("QPushButton { padding: 0; font-size: 18px; }")
        layout.addWidget(self.remove)
        self.per_minute = per_minute
        self.set_unit(unit)
        self.spin.valueChanged.connect(self._rate_changed)

    def _rate_changed(self, value: float) -> None:
        self.per_minute = round(rate_to_min(value, self.unit), 8)

    def set_unit(self, unit: str) -> None:
        # 每次都从原始每分钟值重新显示，避免把显示时的舍入误差写回配方。
        self.unit = unit
        display = rate_display_value(self.per_minute, unit)
        with QSignalBlocker(self.spin):
            self.spin.setDecimals(8 if unit == "sec" else 7)
            self.spin.setMaximum(max(1_000_000_000, display))
            self.spin.setSuffix(" /秒" if unit == "sec" else " /分")
            self.spin.setValue(display)


class _ProductRows(QWidget):
    changed = Signal()

    def __init__(self, choice_cls, window, mode, unit):
        super().__init__()
        self.choice_cls = choice_cls
        self.main_window = window
        self.mode = mode
        self.unit = unit
        self.label = "输入物料" if mode == "input" else "产出物品"
        self.rows: list[_RateRow] = []
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(6)
        header = QHBoxLayout()
        self.add = button(f"＋ 添加{self.label}", "link", self._add_row)
        header.addWidget(self.add)
        header.addStretch(1)
        self.count = lbl("", "muted")
        header.addWidget(self.count)
        self.column.addLayout(header)
        self.empty = lbl("无输入物料时可留空" if mode == "input" else "请至少添加一个产出物品", "muted")
        self.column.addWidget(self.empty)

    def _update_header(self) -> None:
        n = len(self.rows)
        self.empty.setVisible(not n)
        self.add.setEnabled(n < MAX_RECIPE_ROWS)
        status = "已达上限" if n >= MAX_RECIPE_ROWS else ("可选" if self.mode == "input" else "必填")
        self.count.setText(f"{status}   {n} / {MAX_RECIPE_ROWS}")

    def _add_row(self, product="", per_minute=0.0) -> None:
        row = _RateRow(self.choice_cls, self.main_window, self.mode, self.unit, product, per_minute)
        row.choice.on_change = self.changed.emit
        row.spin.valueChanged.connect(self.changed)
        row.remove.clicked.connect(lambda: self._remove_row(row))
        self.column.addWidget(row)
        self.rows.append(row)
        self._update_header()
        self.changed.emit()

    def _remove_row(self, row: _RateRow) -> None:
        self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self._update_header()
        self.changed.emit()

    def load(self, items: list[dict]) -> None:
        for row in list(self.rows):
            self._remove_row(row)
        for item in items:
            self._add_row(str(item.get("product") or ""), float(item.get("per_minute") or 0))
        self._update_header()

    def draft_rows(self) -> list[dict]:
        # 草稿保留未填完、重复及空白行，只有发布时才校验。
        return [{"product": row.choice.value, "per_minute": row.per_minute} for row in self.rows]

    def set_unit(self, unit: str) -> None:
        self.unit = unit
        for row in self.rows:
            row.set_unit(unit)

    def collect(self) -> list[dict]:
        if len(self.rows) > MAX_RECIPE_ROWS:
            raise ValueError(f"{self.label}最多可填 {MAX_RECIPE_ROWS} 行。")
        result = []
        seen = set()
        for i, row in enumerate(self.rows, start=1):
            name = row.choice.value.strip()
            if not name and not row.per_minute:
                continue
            if not name:
                raise ValueError(f"请为第 {i} 行{self.label}选择物品。")
            if row.per_minute <= 0:
                raise ValueError(f"「{name}」的速度要大于 0。")
            if name in seen:
                raise ValueError(f"{self.label}「{name}」重复，请合并为一行。")
            seen.add(name)
            result.append({"product": name, "per_minute": row.per_minute})
        if not result and self.mode == "output":
            raise ValueError("请至少填一个产出物品。")
        return result


class ProductionEditor(QWidget):
    non_manufacturing_changed = Signal(bool)
    changed = Signal()

    def __init__(self, choice_cls, parent=None):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        header = QHBoxLayout()
        self.nonman = QCheckBox("非制造型蓝图")
        header.addWidget(self.nonman)
        header.addStretch(1)
        self.unit_label = lbl("计量单位", "muted")
        header.addWidget(self.unit_label)
        self.unit = QComboBox()
        self.unit.addItem("每分钟", "min")
        self.unit.addItem("每秒", "sec")
        self.unit.setCurrentIndex(1 if getattr(parent, "unit_pref", "min") == "sec" else 0)
        self.unit.setAccessibleName("计量单位")
        self.unit.setMinimumWidth(102)
        header.addWidget(self.unit)
        column.addLayout(header)
        self.inputs = _ProductRows(choice_cls, parent, "input", self.unit.currentData())
        self.outputs = _ProductRows(choice_cls, parent, "output", self.unit.currentData())
        column.addWidget(self.inputs)
        column.addWidget(self.outputs)
        self.note = lbl("保存时将清空此蓝图的输入和产出。", "muted", wrap=True)
        self.note.hide()
        column.addWidget(self.note)
        self.nonman.toggled.connect(self._toggle)
        self.unit.currentIndexChanged.connect(self._change_unit)
        self.inputs.changed.connect(self.changed)
        self.outputs.changed.connect(self.changed)
        self.load_data({})

    def _change_unit(self) -> None:
        self.inputs.set_unit(self.unit.currentData())
        self.outputs.set_unit(self.unit.currentData())
        self.changed.emit()

    def _toggle(self, checked: bool) -> None:
        for widget in (self.unit_label, self.unit, self.inputs, self.outputs):
            widget.setVisible(not checked)
        self.note.setVisible(checked)
        self.non_manufacturing_changed.emit(checked)
        self.changed.emit()

    def set_non_manufacturing(self, checked: bool) -> None:
        self.nonman.setChecked(checked)

    def is_non_manufacturing(self) -> bool:
        return self.nonman.isChecked()

    def load_data(self, bp: dict) -> None:
        unit = bp.get("draft_unit")
        if unit in ("sec", "min"):
            self.unit.setCurrentIndex(self.unit.findData(unit))
        outputs = bp.get("outputs") or []
        product = bp.get("final_product")
        if not outputs and product and product != "未分类":
            outputs = [{"product": product, "per_minute": bp.get("per_minute")}]
        if not outputs and not unit:
            outputs = [{}]  # 新稿默认一行，草稿允许用户主动删除所有行。
        self.inputs.load(bp.get("inputs") or [])
        self.outputs.load(outputs)
        self.set_non_manufacturing("非制造型蓝图" in (bp.get("tags_list") or []))

    def draft_data(self) -> dict:
        return {"draft_unit": self.unit.currentData(), "inputs": self.inputs.draft_rows(),
                "outputs": self.outputs.draft_rows()}

    def collect(self) -> dict:
        if self.is_non_manufacturing():
            return {"final_product": "", "per_minute": 0.0, "inputs": [], "outputs": []}
        return {"inputs": self.inputs.collect(), "outputs": self.outputs.collect()}
