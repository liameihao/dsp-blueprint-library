"""戴森球投稿、作者和管理员编辑共用的手填框。"""

from __future__ import annotations

from PySide6.QtWidgets import QLineEdit, QMessageBox

from ..equivalent import manual_equivalent, title_equivalent


class EquivalentEdit(QLineEdit):
    def __init__(self, title: QLineEdit, bp: dict | None = None):
        super().__init__()
        self.setAccessibleName("戴森球当量")
        self.setToolTip("手填非负整数可覆盖标题。清空后取标题末尾的 --数字，无法识别时显示未知。")
        self._title = title
        self._fallback = ""
        self._original = (str(bp["dyson_equivalent"]) if bp and bp.get("dyson_equivalent_source") == "manual"
                          else "")
        self.setText(self._original)
        title.textChanged.connect(self._preview)
        self._preview()

    def set_fallback(self, title: str) -> None:
        self._fallback = title
        self._preview()

    def _preview(self) -> None:
        value, source = title_equivalent(self._title.text().strip() or self._fallback.strip())
        if source == "overflow":
            text = "未知，标题数字过大，请核对"
        elif value is None:
            text = "未知，可填非负整数"
        else:
            text = f"自动识别 {value}"
        self.setPlaceholderText(text)

    def valid(self) -> bool:
        try:
            manual_equivalent(self.text())
        except ValueError as exc:
            QMessageBox.information(self, "请检查戴森球当量", str(exc))
            self.setFocus()
            return False
        return True

    def changes(self) -> dict:
        # 未改的值不回传，避免把自动识别的数值变成手填，或覆盖其他客户端的新值。
        if self.text().strip() == self._original:
            return {}
        return {"dyson_equivalent": manual_equivalent(self.text())}
