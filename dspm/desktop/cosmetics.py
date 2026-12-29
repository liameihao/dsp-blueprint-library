"""商城、名片和蓝图卡片共用同一套装扮。所有绘图资源来自安装包。"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from ..economy import BLUEPRINT_BORDERS, SHOP_ITEMS
from .profile_widgets import ProfileName
from .theme import asset_path
from .widgets import lbl

_TITLES = {item["code"]: item["name"] for item in SHOP_ITEMS if item["kind"] == "title"}
_FRAMES = ("frame_orbit", "frame_bolt")
_ART = (*_FRAMES, *BLUEPRINT_BORDERS, *_TITLES)


def equipped(user: dict | None, kind: str) -> str:
    slots = (user or {}).get("equipped")
    code = slots.get(kind) if isinstance(slots, dict) else None
    return code if isinstance(code, str) else ""


@lru_cache(maxsize=len(_ART))
def _renderer(code: str) -> QSvgRenderer:
    # 服务器返回的任意商品名、文件路径和网址都不能作为 SVG 来源。
    if code not in _ART:
        raise ValueError("未知装扮")
    return QSvgRenderer(str(asset_path(f"cosmetics/{code}.svg")))


def draw_border(painter: QPainter, code: str, rect: QRectF) -> None:
    if code in BLUEPRINT_BORDERS:
        _renderer(code).render(painter, rect)


def frame_avatar(portrait: QPixmap, user: dict | None) -> QPixmap:
    code = equipped(user, "avatar_frame")
    if code not in _FRAMES or not _renderer(code).isValid():
        return portrait
    result = QPixmap(portrait.size())
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    rect = QRectF(result.rect())
    # 160 单位的图稿中，人物占正中心直径 112 的圆，给星环和电弧留出外沿。
    pad = rect.width() * 24 / 160
    painter.drawPixmap(rect.adjusted(pad, pad, -pad, -pad), portrait, rect)
    _renderer(code).render(painter, rect)
    painter.end()
    return result


def draw_aurora(painter: QPainter, rect: QRectF, text: str) -> None:
    width = min(rect.width(), painter.fontMetrics().horizontalAdvance(text))
    glow = QLinearGradient(rect.left(), 0, rect.left() + max(1, width), 0)
    for point, color in ((0, "#75ffd9"), (.44, "#70e2ff"), (.72, "#95b5ff"), (1, "#e0a2ff")):
        glow.setColorAt(point, QColor(color))
    painter.setPen(QPen(QBrush(glow), 1))
    painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)


class _AuroraName(ProfileName):
    def paintEvent(self, event):
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, self.width())
        draw_aurora(painter, QRectF(self.contentsRect()), text)
        painter.end()


def profile_name(user: dict) -> ProfileName:
    label = _AuroraName if equipped(user, "name_effect") == "effect_aurora" else ProfileName
    return label(user.get("display_name") or user.get("username") or "未命名用户")


def emblem(code: str, size: int) -> QPixmap:
    result = QPixmap(size * 2, size * 2)
    result.fill(Qt.transparent)
    if code in _TITLES:
        painter = QPainter(result)
        _renderer(code).render(painter, QRectF(result.rect()))
        painter.end()
    result.setDevicePixelRatio(2)
    return result


def title_badge(user: dict) -> QFrame | None:
    code = equipped(user, "title")
    if code not in _TITLES:
        return None
    badge = QFrame()
    badge.setAccessibleName(_TITLES[code])
    row = QHBoxLayout(badge)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    icon = QLabel()
    icon.setPixmap(emblem(code, 22))
    row.addWidget(icon)
    text = lbl(_TITLES[code])
    color = {"title_tyson": "#ffd472", "title_traveler": "#96e1ff", "title_fisher": "#76e1cc"}[code]
    text.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600;")
    row.addWidget(text)
    return badge
