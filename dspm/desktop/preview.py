"""蓝图详情页的图片入口和大图查看器。"""

from __future__ import annotations

import base64

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout, QPushButton,
    QSizePolicy, QVBoxLayout,
)

from ..kinds import valid_kind
from .theme import C_CYAN, C_LINE, C_MUTED, asset_path
from .widgets import button, lbl


class PreviewButton(QPushButton):
    """整张缩略图都能点击，保留原始分辨率供查看器使用。"""

    def __init__(self, bp: dict, parent=None):
        super().__init__("查看大图", parent)
        self.title = str(bp.get("title") or "未命名蓝图")
        self.image = QPixmap()
        data = str(bp.get("preview") or "")
        if data.startswith("data:image/") and ";base64," in data:
            try:
                self.image.loadFromData(base64.b64decode(data.split(",", 1)[1]))
            except ValueError:
                pass
        source = "蓝图预览"
        if self.image.isNull():
            source = "默认封面"
            kind = valid_kind(bp.get("kind"))
            self.image.load(str(asset_path(f"defaults/{kind}.png")))
        if self.image.isNull():
            self.setText("暂无预览图")
            self.setEnabled(False)
            return
        self.caption = f"{source}  ·  {self.image.width()} × {self.image.height()}"
        self.setAccessibleDescription(self.caption)
        self.setToolTip("点击查看大图，支持滚轮缩放和拖动平移")
        self.setCursor(Qt.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.clicked.connect(self._open)

    def heightForWidth(self, width):
        if self.image.isNull():
            return super().heightForWidth(width)
        return 40 + min(260, max(110, round((width - 12) * self.image.height() / self.image.width())))

    def paintEvent(self, event):
        if self.image.isNull():
            return super().paintEvent(event)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        area = frame.adjusted(6, 6, -6, -34)
        target = QRectF(self.image.rect())
        target.setSize(target.size().scaled(area.size(), Qt.KeepAspectRatio))
        target.moveCenter(area.center())
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(QColor(C_CYAN if self.underMouse() or self.hasFocus() else C_LINE))
        p.setBrush(QColor("#06171f"))
        p.drawRoundedRect(frame, 10, 10)
        p.drawPixmap(target, self.image, QRectF(self.image.rect()))
        footer = frame.adjusted(12, frame.height() - 34, -12, 0)
        p.setPen(QColor(C_MUTED))
        p.drawText(footer, Qt.AlignVCenter | Qt.AlignLeft, self.caption)
        p.setPen(QColor(C_CYAN))
        p.drawText(footer, Qt.AlignVCenter | Qt.AlignRight, self.text() + "  ↗")
        p.end()

    def _open(self):
        dialog = PreviewDialog(self.image, self.title, self.caption, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setModal(True)
        dialog.show()


class _ImageView(QGraphicsView):
    """Qt 负责拖拽和裁剪，缩放直接作用于原图。"""

    zoomChanged = Signal(float)

    def __init__(self, image: QPixmap):
        super().__init__()
        self.fitting = True
        self.zoom = 1.0
        self.setScene(QGraphicsScene(self))
        self.scene().addPixmap(image).setTransformationMode(Qt.SmoothTransformation)
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QColor("#030d13"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def set_zoom(self, level: float | None = None):
        """None 表示随窗口适配。1:1 时一个原图像素对应一个屏幕像素。"""
        rect = self.sceneRect()
        if rect.isEmpty() or self.viewport().size().isEmpty():
            return
        dpr = self.viewport().devicePixelRatioF()
        fit = min(self.viewport().width() / rect.width(), self.viewport().height() / rect.height()) * dpr
        self.fitting = level is None
        self.zoom = max(min(0.1, fit), min(16.0, fit if level is None else level))
        self.setTransform(QTransform.fromScale(self.zoom / dpr, self.zoom / dpr))
        self.setDragMode(QGraphicsView.ScrollHandDrag if self.zoom > fit else QGraphicsView.NoDrag)
        self.zoomChanged.emit(self.zoom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_zoom(None if self.fitting else self.zoom)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta:
            event.ignore()
            return
        # 以事件坐标为准，首次滚动时也能固定光标下的图像位置。
        pos = event.position().toPoint()
        focus = self.mapToScene(pos)
        steps = max(-4, min(4, delta / 120))
        self.set_zoom(self.zoom * 1.25 ** steps)
        offset = self.mapFromScene(focus) - pos
        for bar, diff in ((self.horizontalScrollBar(), offset.x()), (self.verticalScrollBar(), offset.y())):
            bar.setValue(bar.value() + diff)
        event.accept()


class PreviewDialog(QDialog):
    def __init__(self, image: QPixmap, title: str, caption: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{title} · 图片预览")
        self.resize(QSize(1080, 720).boundedTo(self.screen().availableSize() * 0.9))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        top = QHBoxLayout()
        info = QVBoxLayout()
        info.setSpacing(3)
        self.name = lbl("", "h2")
        self.name.setTextFormat(Qt.PlainText)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title = title
        info.addWidget(self.name)
        info.addWidget(lbl(caption, "muted"))
        top.addLayout(info, 1)
        self.full = button("全屏", "ghost", self._toggle_fullscreen, "切换全屏 (F11)")
        top.addWidget(self.full)
        top.addWidget(button("关闭", "ghost", self.close, "关闭预览 (Esc)"))
        layout.addLayout(top)

        self.view = _ImageView(image)
        layout.addWidget(self.view, 1)
        tools = QHBoxLayout()
        self.fit = button("适应窗口", "ghost", self.view.set_zoom)
        self.fit.setCheckable(True)
        self.fit.setStyleSheet("QPushButton:checked { color: #8cead9; background: #16423f; }")
        tools.addWidget(self.fit)
        tools.addWidget(button("1:1", "ghost", lambda: self.view.set_zoom(1.0), "实际像素"))
        self.hint = lbl("滚轮缩放  ·  拖动平移", "muted")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self.hint, 1)
        self.percent = lbl("", "h3")
        self.percent.setAlignment(Qt.AlignCenter)
        self.percent.setFixedWidth(64)
        for text, tip, factor in (("−", "缩小", 0.8), ("+", "放大", 1.25)):
            zoom = button(text, None, lambda f=factor: self.view.set_zoom(self.view.zoom * f), tip)
            zoom.setAccessibleName(tip)
            zoom.setFixedWidth(44)
            tools.addWidget(zoom)
            if factor < 1:
                tools.addWidget(self.percent)
        layout.addLayout(tools)
        self.view.zoomChanged.connect(self._update_zoom)
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)

    def _update_zoom(self, zoom):
        self.percent.setText(f"{zoom:.0%}")
        self.fit.setChecked(self.view.fitting)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.name.setText(self.name.fontMetrics().elidedText(self.title, Qt.ElideRight, self.name.width()))
        self.hint.setText("滚轮缩放  ·  拖动平移" if self.width() >= 550 else "")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self.full.setText("退出全屏" if self.isFullScreen() else "全屏")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11 or (event.key() == Qt.Key_Escape and self.isFullScreen()):
            self._toggle_fullscreen()
            return
        super().keyPressEvent(event)
