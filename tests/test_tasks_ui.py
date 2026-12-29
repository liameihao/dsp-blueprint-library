"""离屏验证异步读取、写入进度和操作期间的关闭保护。"""

import os
import tempfile
import time
import unittest
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QThreadPool, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class TaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import tasks

        cls.tasks = tasks
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # 私有线程池保证旧查询阻塞时仍能运行新查询，也不等待其他测试的任务。
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(2)
        pool = patch.object(self.tasks, "QThreadPool", SimpleNamespace(globalInstance=lambda: self.pool))
        pool.start()
        self.addCleanup(pool.stop)
        self.release = Event()

    def tearDown(self):
        self.release.set()
        self.assertTrue(self.pool.waitForDone(3000))
        self.app.processEvents()

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition():
            if time.monotonic() > deadline:
                self.fail("后台任务未按时完成")
            QTest.qWait(5)

    def test_latest_request_ignores_late_result(self):
        started = Event()

        def slow():
            started.set()
            self.release.wait(5)
            return "旧数据"

        request = self.tasks.LatestRequest(None)
        received = []
        request.loaded.connect(received.append)
        request.start(slow)
        self.assertTrue(started.wait(3))
        request.start(lambda: "新数据")
        self.wait_for(lambda: not request.loading)
        self.assertEqual(received, ["新数据"])
        self.release.set()
        self.assertTrue(self.pool.waitForDone(3000))
        self.app.processEvents()
        self.assertEqual(received, ["新数据"])

    def test_progress_and_close_guard_until_success(self):
        from dspm.desktop.app import MainWindow

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        api = Mock()
        api.me.return_value = {}
        api.get.return_value = {"views": []}
        api.list_blueprints.return_value = {"total": 0, "items": [], "page_size": 15}
        window = MainWindow(api, Mock(), tmp.name)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.announcement.stop()
        window.setAttribute(Qt.WA_DontShowOnScreen, True)
        window.show()

        def work(report):
            report(2, 5)
            self.release.wait(5)
            return "写入完成"

        results = []
        self.tasks.run_operation(window, "写入", "处理中", work,
                                 lambda result: results.append((result, get_ident())))
        dialog = window.findChild(self.tasks.OperationDialog)
        self.wait_for(lambda: dialog.progress.value() == 2)
        self.assertEqual(dialog.progress.maximum(), 5)
        self.assertFalse(dialog.close())
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(window.close())
        self.tasks.run_operation(window, "重复写入", "处理中", work, results.append)
        self.assertEqual(len(window.findChildren(self.tasks.OperationDialog)), 1)
        self.release.set()
        self.wait_for(lambda: bool(results))
        self.assertEqual(results, [("写入完成", get_ident())])
        self.assertTrue(window.close())

    def test_failure_warns_without_success_callback(self):
        def work(report):
            raise OSError("目标目录不可写")

        window = QWidget()
        self.addCleanup(window.deleteLater)
        success = Mock()
        with patch.object(self.tasks.QMessageBox, "warning") as warning:
            self.tasks.run_operation(window, "同步", "正在同步", work, success)
            self.wait_for(lambda: warning.called)
            warning.assert_called_once_with(window, "同步失败", "目标目录不可写")
        success.assert_not_called()
        self.assertFalse(any(d.running for d in window.findChildren(self.tasks.OperationDialog)))
