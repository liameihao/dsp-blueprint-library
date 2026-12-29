"""收藏和浏览历史只属于登录账号。对比基准仅保存在本次窗口中。"""

from __future__ import annotations

from collections import deque
from urllib.parse import urlencode

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ..kinds import KINDS, kind_label, valid_kind
from .api import ApiError
from .compare import CompareDialog
from .navigation import ReturnPoint, restore_after_layout
from .tasks import LatestRequest, run_operation
from .widgets import ElidedLabel, set_scroll_content, button, chip, fmt_time, lbl, login_label


class ComparisonBar(QFrame):
    """跨页面选择两张图。仅重新读取可见详情，不请求原件。"""

    changed = Signal()

    def __init__(self, window):
        super().__init__()
        self.w = window
        self.anchor = None
        self.setObjectName("comparisonBar")
        self.setStyleSheet("QFrame#comparisonBar {background:#11343c; border-top:1px solid #30636b;}")
        row = QHBoxLayout(self)
        row.setContentsMargins(28, 9, 28, 9)
        row.setSpacing(16)
        row.addWidget(lbl("对比基准 A", "ok"))
        self.title = ElidedLabel("")
        self.title.setProperty("role", "h3")
        row.addWidget(self.title, 1)
        row.addWidget(lbl("再选一张同类型蓝图", "muted"))
        row.addWidget(button("取消对比", "ghost", self.clear))
        self.hide()

    def clear(self):
        self.anchor = None
        self.title.set_full_text("")
        self.hide()
        self.changed.emit()

    def choose(self, item):
        if self.anchor is None:
            self.anchor = item
            self.title.set_full_text(f"{kind_label(item['kind'])}  ·  {item['title']}")
            self.show()
            self.changed.emit()
        elif item["id"] == self.anchor["id"]:
            self.clear()
        elif item["kind"] == self.anchor["kind"]:
            api, first = self.w.api, self.anchor["id"]

            def fetch_pair(_):
                try:
                    return api.blueprint(first), api.blueprint(item["id"])
                except ApiError as exc:
                    if exc.status == 404:  # 普通账号看不到下架图的详情。
                        return None
                    raise

            run_operation(self.w, "蓝图对比", "正在读取两张蓝图的详情…", fetch_pair, self._show_pair)

    def _show_pair(self, pair):
        if (not pair or any(bp.get("status") != "published" for bp in pair)
                or valid_kind(pair[0].get("kind")) != valid_kind(pair[1].get("kind"))):
            QMessageBox.warning(self.w, "无法对比", "蓝图已下架或类型已变更，请重新选择。")
            self.clear()
            self.w.refresh_current()
            return
        dialog = CompareDialog(*pair, self.w, unit=self.w.unit_pref)
        dialog.exec()
        dialog.deleteLater()


class CompareButton(QPushButton):
    def __init__(self, bar, bp=None, *, compact=False):
        super().__init__()
        self.bar = bar
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("variant", "ghost")
        if compact:
            self.setStyleSheet("""
                QPushButton { background:rgba(5,21,29,220); color:#c0e3e6; border:1px solid #395965;
                              border-radius:7px; padding:4px 9px; font-size:12px; }
                QPushButton:hover { background:#205059; border-color:#74d8c7; }
                QPushButton:disabled { color:#8da5ac; border-color:#2e4750; }
            """)
        self.set_blueprint(bp)
        bar.changed.connect(self._update)
        self.clicked.connect(self._choose)

    def set_blueprint(self, bp):
        self.item = None
        if bp and bp.get("status", "published") == "published":
            self.item = {"id": bp["id"], "title": bp.get("title") or "未命名蓝图",
                         "kind": valid_kind(bp.get("kind"))}
        self._update()

    def _choose(self):
        if self.item:
            self.bar.choose(self.item)

    def _update(self):
        anchor = self.bar.anchor
        self.setEnabled(bool(self.item))
        if not self.item or not anchor:
            text, help_text = "＋ 对比", "选作对比基准 A"
        elif anchor["id"] == self.item["id"]:
            text, help_text = "✓ 已选 A", "点击取消选择"
        elif anchor["kind"] != self.item["kind"]:
            self.setEnabled(False)
            text, help_text = "类型不同", "请选择与 A 同类型的蓝图"
        else:
            text, help_text = "与 A 对比", "查看两张蓝图的差异"
        self.setText(text)
        self.setToolTip(help_text)


def set_favorite(window, bp, success):
    api = window.api
    data = {"blueprint_id": bp["id"], "on": not bp.get("favorited"),
            "expected_user_id": window.user["id"]}
    run_operation(window, "更新收藏", "正在保存到当前账号…",
                  lambda _: api.post("/api/me/favorites", data), success)


class PersonalPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._failed)
        self.visits = LatestRequest(self)
        self.visits.loaded.connect(self._next_visit)
        self.visits.failed.connect(self._visit_failed)
        self._pending = deque()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 18)
        layout.setSpacing(14)
        title = QHBoxLayout()
        title.addWidget(lbl("收藏与历史", "h1"))
        title.addStretch()
        self.count = lbl("", "muted")
        title.addWidget(self.count)
        layout.addLayout(title)

        filters = QHBoxLayout()
        switch = QFrame()
        switch.setObjectName("kindSwitch")
        segments = QHBoxLayout(switch)
        segments.setContentsMargins(4, 4, 4, 4)
        self.tabs = []
        for i, name in enumerate(("我的收藏", "浏览历史")):
            tab = button(name, on_click=lambda index=i: self._switch(bool(index)))
            tab.setCheckable(True)
            self.tabs.append(tab)
            segments.addWidget(tab)
        filters.addWidget(switch)
        filters.addSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索标题或作者")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self._search)
        filters.addWidget(self.search, 1)
        self.kind = QComboBox()
        self.kind.addItem("全部类型", "")
        for kind in KINDS:
            self.kind.addItem(kind_label(kind), kind)
        self.kind.currentIndexChanged.connect(self._search)
        filters.addWidget(self.kind)
        filters.addWidget(button("搜索", "primary", self._search))
        layout.addLayout(filters)

        options = QHBoxLayout()
        self.allow_favorites = QCheckBox("允许新增收藏")
        self.allow_favorites.clicked.connect(self._set_preference)
        options.addWidget(self.allow_favorites)
        self.recording = QCheckBox("记录浏览历史")
        self.recording.clicked.connect(self._set_preference)
        options.addWidget(self.recording)
        self.note = lbl("", "muted", wrap=True)
        options.addWidget(self.note, 1)
        self.clear_button = button("清空历史", "danger", self._clear)
        options.addWidget(self.clear_button)
        layout.addLayout(options)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll, 1)
        nav = QHBoxLayout()
        nav.addStretch()
        self.prev = button("上一页", "ghost", lambda: self._turn(-1))
        self.page_label = lbl("", "muted")
        self.next = button("下一页", "ghost", lambda: self._turn(1))
        for widget in (self.prev, self.page_label, self.next):
            nav.addWidget(widget)
        nav.addStretch()
        layout.addLayout(nav)
        self.reset_account()

    def record_visit(self, bid):
        # 按打开顺序串行写入。只有历史列表需要等队列清空，详情与导航不等待。
        self._pending.append(bid)
        if not self.visits.loading:
            self._next_visit()

    def _next_visit(self, _=None):
        if self._pending:
            api, uid = self.w.api, self.w.user["id"]
            body = {"blueprint_id": self._pending.popleft(), "expected_user_id": uid}
            self.visits.start(lambda: api.post("/api/me/history", body, timeout=1.5))
        elif self._waiting and self.w.current_key == "personal":
            self.refresh(self._origin)

    def _visit_failed(self, _):
        self.w.statusBar().showMessage("本次浏览记录未能保存。", 4000)
        self._next_visit()

    def stop(self):
        self.request.invalidate()
        self.visits.invalidate()
        self._pending.clear()
        self._waiting = False

    def reset_account(self):
        self.stop()
        self.history = False
        self.tabs[0].setChecked(True)
        self.tabs[1].setChecked(False)
        self.allow_favorites.setChecked(False)
        self.recording.setChecked(False)
        self.page = 1
        self.search.setText("")  # clear() 会把上一账号的关键词留在撤销栈中。
        with QSignalBlocker(self.kind):
            self.kind.setCurrentIndex(0)
        self._prepare()
        set_scroll_content(self.scroll, QWidget())

    def _switch(self, history):
        self.history = history
        self.tabs[0].setChecked(not history)
        self.tabs[1].setChecked(history)
        self._search()

    def _search(self):
        self.page = 1
        self.refresh()

    def _turn(self, step):
        self.page += step
        self.refresh()

    def _prepare(self):
        self.count.clear()
        self.note.clear()
        for w in (self.prev, self.next, self.page_label, self.allow_favorites, self.recording, self.clear_button):
            w.hide()

    def refresh(self, origin=None):
        self._origin = origin
        self._waiting = self.history and self.visits.loading
        self._prepare()
        if not self.w.user:
            self._message("登录后可查看自己的收藏与浏览历史。", login_label(self.w), self.w.open_login)
            return
        self.count.setText("正在读取…")
        self.scroll.setEnabled(False)
        if self._waiting:
            self.request.invalidate()
            return
        name = "history" if self.history else "favorites"
        query = urlencode({"page": self.page, "q": self.search.text().strip(), "kind": self.kind.currentData()})
        api = self.w.api
        self.request.start(lambda: api.get(f"/api/me/{name}?{query}"))

    def _failed(self, message):
        self.count.clear()
        self._message(message, "重新加载", self.refresh)

    def _message(self, text, action, callback):
        host = QWidget()
        col = QVBoxLayout(host)
        col.addStretch()
        message = lbl(text, "muted", wrap=True)
        message.setAlignment(Qt.AlignCenter)
        col.addWidget(message)
        col.addWidget(button(action, "primary", callback), 0, Qt.AlignCenter)
        col.addStretch()
        self.scroll.setEnabled(True)
        set_scroll_content(self.scroll, host)

    def _render(self, data):
        self.scroll.setEnabled(True)
        self.page = data["page"]
        self.count.setText(f"共 {data['total']} 张")
        self.allow_favorites.setChecked(data.get("favorites_enabled", True))
        if self.history:
            self.recording.setChecked(data["history_enabled"])
            self.recording.show()
            self.clear_button.show()
            if data["history_enabled"]:
                where = "记录保存在服务器。" if getattr(self.w.api, "remote", False) is True else ""
                self.note.setText(f"{where}只记录主动打开的详情，保留最近 {data['history_limit']} 张不同蓝图。重复浏览会置顶。")
            else:
                self.note.setText("已暂停记录。已有历史仍可查看、逐条移除或清空。")
        else:
            self.allow_favorites.show()
            self.note.setText("手动收藏不扣积分，也不会自动订阅或下载。关闭后仍可查看和取消已有收藏。")
        if not data["items"]:
            if self.kind.currentData() or self.search.text().strip():
                self._message("没有符合条件的蓝图。", "清除筛选", self._reset_filters)
            else:
                text = "暂无浏览记录。" if self.history else "还没有收藏。"
                if not self.history and self.allow_favorites.isChecked():
                    text += "在详情页点「收藏」即可加入。"
                self._message(text, "去蓝图广场", lambda: self.w.show_page("catalog"))
            return
        host = QWidget()
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(9)
        for item in data["items"]:
            col.addWidget(self._row(item))
        col.addStretch()
        set_scroll_content(self.scroll, host)
        if data["pages"] > 1:
            for w in (self.prev, self.next, self.page_label):
                w.show()
            self.prev.setEnabled(self.page > 1)
            self.next.setEnabled(self.page < data["pages"])
            self.page_label.setText(f"  {self.page} / {data['pages']}  ")
        if self._origin:
            restore_after_layout(self, self._origin, host)

    def _reset_filters(self):
        self.search.clear()
        with QSignalBlocker(self.kind):
            self.kind.setCurrentIndex(0)
        self._search()

    def _row(self, item):
        card = QFrame()
        card.setProperty("card", True)
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 13, 16, 13)
        row.setSpacing(12)
        badge = chip(item["kind"])
        badge.setFixedWidth(62)
        badge.setAlignment(Qt.AlignCenter)
        row.addWidget(badge)
        info = QVBoxLayout()
        title = ElidedLabel(item["title"] or "未命名蓝图")
        title.setProperty("role", "h3")
        info.addWidget(title)
        meta = ElidedLabel("   ·   ".join(filter(None, (item["author_name"], item["category"], item["game_version"]))))
        meta.setProperty("role", "muted")
        info.addWidget(meta)
        row.addLayout(info, 1)
        row.addWidget(lbl(fmt_time(item["saved_at"]), "muted"))
        bid = item["id"]
        row.addWidget(button("查看", "ghost", lambda: self.w.open_detail(bid)))
        compare = CompareButton(self.w.comparison, item)
        save = button("取消收藏" if item["favorited"] else "收藏", "ghost",
                      lambda: set_favorite(self.w, item, self._updated))
        if not item["favorited"] and not self.allow_favorites.isChecked():
            save.setEnabled(False)
            save.setToolTip("已暂停新增收藏，可在「我的收藏」中开启。")
        for action in (compare, save):
            action.setMinimumWidth(92)
            row.addWidget(action)
        if self.history:
            api, uid = self.w.api, self.w.user["id"]
            row.addWidget(button("移除", "link", lambda: run_operation(
                self.w, "移除记录", "正在移除这条浏览记录…",
                lambda _: api.delete(f"/api/me/history/{bid}", {"expected_user_id": uid}), self._updated)))
        return card

    def _updated(self, _):
        self.refresh(ReturnPoint.capture(self.w))

    def _set_preference(self, enabled):
        # 服务端确认后再更新，失败时保留原来的开关状态。
        toggle = self.recording if self.history else self.allow_favorites
        toggle.setChecked(not enabled)
        path = "/api/me/history/recording" if self.history else "/api/me/favorites/enabled"
        data = {"enabled": enabled, "expected_user_id": self.w.user["id"]}
        api = self.w.api
        run_operation(self.w, toggle.text(), "正在保存当前账号的偏好…",
                      lambda _: api.post(path, data), self._updated)

    def _clear(self):
        if QMessageBox.question(self, "清空浏览历史", "要删除本账号的全部浏览记录吗？包括筛选外的记录。此操作无法撤销。",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        api, uid = self.w.api, self.w.user["id"]
        run_operation(self.w, "清空浏览历史", "正在清空当前账号的记录…",
                      lambda _: api.delete("/api/me/history", {"confirm": True, "expected_user_id": uid}), self._updated)
