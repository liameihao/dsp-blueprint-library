"""设置页的蓝图库备份与恢复。切换库时重新建立本地服务和登录状态。"""

from __future__ import annotations

import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QMessageBox, QVBoxLayout

from ..backup import copy_database_snapshot, create_backup, restore_backup, sqlite_uri
from ..paths import publish_new_file
from .tasks import run_operation
from .widgets import button, fmt_bytes, lbl, link_button


def _database_copy(data_dir: Path, path: Path):
    # 失败时仅清理暂存目录，绝不删除或覆盖备份期间其他程序写入的同名文件。
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"文件已存在：{path}")
    with tempfile.TemporaryDirectory(prefix=".dspm-", dir=path.parent) as tmp:
        snapshot = Path(tmp) / "dspm.db"
        with closing(sqlite3.connect(snapshot)) as dst:
            copy_database_snapshot(data_dir.resolve() / "dspm.db", dst)
        publish_new_file(snapshot, path)
    return path


def check_library(path: Path) -> None:
    """选择目录和实际切换时都要核实，避免原目录被移走后自动创建空库。"""
    path = path.resolve()
    database, uploads = path / "dspm.db", path / "uploads"
    if not database.is_file() or not uploads.is_dir():
        raise FileNotFoundError("请选择包含 dspm.db 和 uploads 的完整蓝图库。")
    if database.resolve() != database or uploads.resolve() != uploads:
        raise OSError("数据库或原件目录指向其他位置，请选择独立的完整蓝图库。")
    with closing(sqlite3.connect(sqlite_uri(database) + "?mode=ro", uri=True)) as db:
        db.execute("SELECT id, fingerprint FROM blueprints LIMIT 0")
        db.execute("SELECT id, username FROM users LIMIT 0")


class LibraryPanel(QFrame):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.setProperty("card", True)
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(lbl("备份与恢复", "h2"))
        head.addStretch()
        head.addWidget(link_button("打开其他蓝图库…", self._open))
        column.addLayout(head)
        column.addWidget(lbl("完整备份含账号和蓝图原件，压缩包未加密，请妥善保管。"
                             "本机设置、登录状态、浏览历史和未发布草稿不会打包。", "muted", wrap=True))
        actions = QHBoxLayout()
        actions.addWidget(button("完整备份…", "primary", self._backup))
        actions.addWidget(button("从备份恢复…", "ghost", self._restore))
        actions.addStretch()
        actions.addWidget(link_button("仅备份数据库（不含原件）", self._database))
        column.addLayout(actions)

    def _save_path(self, name, suffix):
        initial = Path.home() / f"DSP蓝图库-{time.strftime('%Y%m%d-%H%M%S')}.{suffix}"
        dest, _ = QFileDialog.getSaveFileName(self, name, str(initial), f"{name} (*.{suffix})")
        if not dest:
            return None
        path = Path(dest)
        if path.suffix.lower() != "." + suffix:
            path = path.with_name(f"{path.name}.{suffix}")
        if path.exists():
            QMessageBox.warning(self, "请另选文件名", "为保留原文件，请选择一个新的文件名。")
            return None
        return path

    def _database(self):
        path = self._save_path("数据库备份", "db")
        if path:
            data = self.w.data_dir
            run_operation(self.w, "备份数据库", "正在保存数据库快照。文件可能含有效会话和浏览历史，请妥善保管。",
                          lambda _: _database_copy(data, path),
                          lambda dest: QMessageBox.information(self, "已备份数据库",
                                                                f"{dest}\n\n文件可能包含登录会话和浏览历史，请勿共享。"))

    def _backup(self):
        path = self._save_path("完整备份", "zip")
        if path:
            data = self.w.data_dir
            run_operation(self.w, "备份蓝图库", "正在保存数据库快照、打包并核对蓝图原件。",
                          lambda progress: create_backup(data, path, progress=progress),
                          lambda result: QMessageBox.information(
                              self, "完整备份已保存",
                              f"已保存 {result['blueprints']} 张蓝图，压缩前 {fmt_bytes(result['bytes'])}。\n\n{path}"))

    def _restore(self):
        archive, _ = QFileDialog.getOpenFileName(self, "选择可信的完整备份", "", "完整备份 (*.zip)")
        if not archive:
            return
        folder = QFileDialog.getExistingDirectory(
            self, "选择空目录，当前蓝图库将保留", str(Path(archive).parent),
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if not folder:
            return
        # 保留最后一级目录名，以便恢复前检查符号链接和 Windows 目录联接。
        selected = Path(folder)
        path = selected.parent.resolve() / selected.name
        current = self.w.data_dir.resolve()
        if path == current or current in path.parents:
            QMessageBox.warning(self, "请另选目录", "请在当前蓝图库目录之外选择空文件夹。")
            return
        run_operation(self.w, "恢复蓝图库", "正在校验备份文件并还原到独立目录，当前蓝图库不受影响。",
                      lambda progress: restore_backup(archive, path, progress=progress),
                      lambda result: self._switch(path, f"已恢复 {result['blueprints']} 张蓝图。"))

    def _open(self):
        folder = QFileDialog.getExistingDirectory(self, "选择包含 dspm.db 和 uploads 的蓝图库目录")
        if not folder:
            return
        path = Path(folder).resolve()
        if path == self.w.data_dir.resolve():
            return
        try:
            check_library(path)
        except (OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "无法打开", f"该目录中的数据库不可用。\n{exc}")
            return
        self._switch(path, "仅打开自己信任的蓝图库。")

    def _switch(self, folder, message):
        box = QMessageBox(self)
        box.setWindowTitle("切换蓝图库")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{message}\n{folder}")
        box.setInformativeText("现在打开这个库吗？本次切换不会覆盖原库或更改默认启动目录。"
                               "之后可在设置中重新打开这个文件夹。")
        yes = box.addButton("现在打开", QMessageBox.AcceptRole)
        later = box.addButton("留在当前库", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() is yes:
            self.w.open_library(folder)
