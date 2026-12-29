"""积分商城的试穿区。切换商品只改变本地预览，确认购买后才扣积分。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

from .cosmetics import draw_aurora, draw_border, emblem, equipped, profile_name, title_badge
from .widgets import _CardCover, ElidedLabel, button, lbl, link_button, make_avatar_pixmap


def _valid_price(price):
    return type(price) is int and price >= 0


def _try_on(user, item):
    if not item:
        return user
    current = user.get("equipped")
    slots = dict(current) if isinstance(current, dict) else {}
    slots[item["kind"]] = item["code"]
    return dict(user, equipped=slots)


def _thumbnail(user, item):
    code = item["code"]
    if item["kind"] == "avatar_frame":
        pm = make_avatar_pixmap(_try_on(user, item), 152)
        pm.setDevicePixelRatio(2)
        return pm
    if item["kind"] == "title":
        return emblem(code, 64)
    pm = QPixmap(272, 112)
    pm.fill(QColor("#081823"))
    p = QPainter(pm)
    if code == "effect_aurora":
        font = p.font()
        font.setPixelSize(55)
        font.setBold(True)
        p.setFont(font)
        text = "极光"
        margin = max(0, (pm.width() - p.fontMetrics().horizontalAdvance(text)) / 2)
        draw_aurora(p, QRectF(pm.rect()).adjusted(margin, 0, 0, 0), text)
    else:
        draw_border(p, code, QRectF(pm.rect()))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


class Wardrobe(QWidget):
    def __init__(self, user, items, points, scroll, buy, equip, selection=None):
        super().__init__()
        self.user = user
        self.points = points
        self.scroll = scroll
        self.buy = buy
        self.equip = equip
        self.tiles = {}
        self.showcase = None
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(lbl("积分换装扮", "h2"))
        header.addWidget(lbl(f"已收藏 {sum(bool(it.get('owned')) for it in items)} / {len(items)}", "stat"))
        header.addStretch(1)
        header.addWidget(lbl("点击商品试穿，预览不扣积分", "muted"))
        self.column.addLayout(header)
        grid = QGridLayout()
        grid.setSpacing(10)
        for index, item in enumerate(items):
            tile = self._tile(item)
            self.tiles[item["code"]] = tile
            grid.addWidget(tile, index // 4, index % 4)
        for col in range(4):
            grid.setColumnStretch(col, 1)
        self.column.addLayout(grid)
        if not items:
            self.column.addWidget(lbl("暂时没有可兑换的装扮。", "muted"))
        self._preview(next((it for it in items if it["code"] == selection), None))

    def _wearing(self, item):
        return equipped(self.user, item["kind"]) == item["code"]

    def _tile(self, item):
        tile = button("", on_click=lambda: self._preview(item))
        tile.setObjectName("shopPreview_" + item["code"])
        tile.setCheckable(True)
        tile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        tile.setFixedHeight(140)
        tile.setStyleSheet("""
            QPushButton { background: #0b2029; border: 1px solid #234553; padding: 0; }
            QPushButton:hover, QPushButton:focus { background: #10323e; border-color: #70cabc; }
            QPushButton:checked { background: #113a40; border: 2px solid #75e6cf; }
        """)
        column = QVBoxLayout(tile)
        column.setContentsMargins(6, 6, 6, 9)
        column.setSpacing(3)
        image = QLabel()
        image.setPixmap(_thumbnail(self.user, item))
        image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        name = lbl(item["name"], "h3")
        if self._wearing(item):
            state = "已装备"
        elif item.get("owned"):
            state = "已收藏"
        else:
            state = f"{item['price']} 积分" if _valid_price(item["price"]) else "价格异常"
        status = lbl(state)
        color = "#81edcf" if item.get("owned") else "#ffd18a"
        status.setStyleSheet(f"color: {color}; font-size: 12px;")
        for label in (image, name, status):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            label.setAlignment(Qt.AlignCenter)
            column.addWidget(label)
        tile.setAccessibleName(f"试穿{item['name']}，{state}")
        return tile

    def _preview(self, item):
        for code, tile in self.tiles.items():
            tile.setChecked(item is not None and item["code"] == code)
        preview = _try_on(self.user, item)
        panel = QFrame()
        panel.setObjectName("shopShowcase")
        panel.setStyleSheet("""
            QFrame#shopShowcase { border: 1px solid #28515e; border-radius: 14px;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #163c47, stop:1 #091923); }
        """)
        row = QHBoxLayout(panel)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(16)
        avatar = QLabel()
        pm = make_avatar_pixmap(preview, 232)
        pm.setDevicePixelRatio(2)
        avatar.setPixmap(pm)
        row.addWidget(avatar)
        identity = QVBoxLayout()
        identity.setSpacing(6)
        identity.setAlignment(Qt.AlignVCenter)
        identity.addWidget(profile_name(preview))
        badge = title_badge(preview)
        if badge:
            identity.addWidget(badge, 0, Qt.AlignLeft)
        identity.addWidget(ElidedLabel("@" + (preview.get("username") or "")))
        row.addLayout(identity, 1)
        cover = _CardCover({"author_blueprint_border": equipped(preview, "blueprint_border")},
                           "factory", None)
        cover.setFixedWidth(260)
        cover.setAccessibleName("蓝图封面预览")
        row.addWidget(cover)
        actions = QVBoxLayout()
        actions.setAlignment(Qt.AlignVCenter)
        if item:
            state = "当前装备" if self._wearing(item) else "正在试穿"
            actions.addWidget(lbl(state, "muted"))
            actions.addWidget(lbl(item["name"], "h2"))
            actions.addWidget(self._action(item))
            end = link_button("结束预览", lambda: self._preview(None))
            end.setObjectName("shopEndPreview")
            actions.addWidget(end)
        else:
            actions.addWidget(lbl("当前装扮", "h2"))
            actions.addWidget(lbl("选择下方商品\n查看佩戴效果", "muted"))
        row.addLayout(actions)
        if self.showcase:
            self.column.removeWidget(self.showcase)
            self.showcase.hide()
            self.showcase.setParent(None)
            self.showcase.deleteLater()
        self.showcase = panel
        self.column.insertWidget(1, panel)
        if self.isVisible():
            self.scroll.ensureVisible(0, self.mapTo(self.scroll.widget(), self.rect().topLeft()).y(), 0, 0)

    def _action(self, item):
        code = item["code"]
        if self._wearing(item):
            action = button("卸下", "ghost", lambda: self.equip(kind=item["kind"]))
        elif item.get("owned"):
            action = button("装备", "primary", lambda: self.equip(code=code))
        else:
            price = item["price"]
            if not _valid_price(price):
                action = button("价格异常")
                action.setEnabled(False)
            elif self.points < price:
                action = button(f"还差 {price - self.points} 积分")
                action.setEnabled(False)
            else:
                action = button(f"购买（{price} 积分）", "gold", lambda: self.buy(item))
        action.setObjectName("shopAction_" + code)
        action.setAccessibleName(f"{action.text()} · {item['name']}")
        return action
