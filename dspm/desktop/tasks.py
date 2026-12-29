"""桌面后台任务。工作线程只处理数据，控件只在主线程更新。"""

from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import QDialog, QMessageBox, QProgressBar, QVBoxLayout

from .widgets import lbl, literal_text


class _Signals(QObject):
    finished = Signal(int, object, object)
    progress = Signal(int, int)


class _Worker(QRunnable):
    def __init__(self, version, work, finished, progress=None):
        super().__init__()
        self.version = version
        self.work = work
        self.cancelled = Event()
        self.events = _Signals()
        self.events.finished.connect(finished, Qt.QueuedConnection)
        if progress is not None:
            self.events.progress.connect(progress, Qt.QueuedConnection)

    def run(self):
        if self.cancelled.is_set():
            return
        try:
            result = self.work(self.events.progress.emit)
        except Exception as exc:
            self.events.finished.emit(self.version, None, exc)
        else:
            self.events.finished.emit(self.version, result, None)


class LatestRequest(QObject):
    """只提交最新查询的结果。旧查询已开始时不强行终止网络读取。"""

    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._version = 0
        self._cancel = None

    @property
    def loading(self) -> bool:
        return self._cancel is not None

    def invalidate(self) -> None:
        self._version += 1
        if self._cancel:
            self._cancel.set()
            self._cancel = None

    def start(self, fetch) -> None:
        self.invalidate()
        worker = _Worker(self._version, lambda _progress: fetch(), self._finish)
        self._cancel = worker.cancelled
        QThreadPool.globalInstance().start(worker)

    @Slot(int, object, object)
    def _finish(self, version, result, error):
        if version != self._version:
            return
        self._cancel = None
        if error is not None:
            self.failed.emit(str(error))
        else:
            self.loaded.emit(result)


class OperationDialog(QDialog):
    """文件写入期间保持窗口响应，同时防止重复执行或中途切换账号。"""

    def __init__(self, window, title: str, description: str, on_success):
        super().__init__(window)
        self.on_success = on_success
        self.running = True
        self.setWindowTitle(title)
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setFixedWidth(440)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 22, 24, 22)
        column.setSpacing(12)
        column.addWidget(lbl(title, "h2"))
        column.addWidget(lbl(description, "muted", wrap=True))
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        column.addWidget(self.progress)

    def reject(self):
        if not self.running:
            super().reject()

    def closeEvent(self, event):  # noqa: N802
        if self.running:
            event.ignore()
        else:
            super().closeEvent(event)

    @Slot(int, int)
    def _progress(self, completed, total):
        self.progress.setRange(0, total)
        self.progress.setValue(completed)
        self.progress.setFormat("%v / %m")

    @Slot(int, object, object)
    def _finish(self, _version, result, error):
        self.running = False
        self.accept()
        self.deleteLater()
        if error is not None:
            QMessageBox.warning(self.parentWidget(), self.windowTitle() + "失败", literal_text(str(error)))
        else:
            self.on_success(result)


def run_operation(window, title: str, description: str, work, on_success) -> None:
    """用进度对话框执行 work(report)，成功后在主线程调用 on_success(result)。"""
    if any(d.running for d in window.findChildren(OperationDialog)):
        return
    dialog = OperationDialog(window, title, description, on_success)
    dialog.show()
    worker = _Worker(0, work, dialog._finish, dialog._progress)
    QThreadPool.globalInstance().start(worker)
