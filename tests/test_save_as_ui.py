"""离屏验证详情和裁决下载，文件操作只在临时目录中进行。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class SaveAsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from dspm.desktop import app

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "蓝图.txt"
        self.win = QMainWindow()
        self.addCleanup(self.win.deleteLater)
        self.win.api = Mock()
        self.win.api.blueprint.return_value = {"kind": "mecha", "title": "../装甲"}
        self.win.api.get_raw.return_value = b"blueprint"
        self.win.go_back = Mock()
        self.win.comparison = Mock(anchor=None)
        self.detail = app.DetailPage(self.win)
        self.detail.bp_id = 7
        self.detail._bp = {"kind": "factory", "title": "流水线"}
        self.arbitration = app.ArbitrationPage(self.win)
        for widget in (self.detail, self.arbitration):
            self.addCleanup(widget.deleteLater)
        choose = patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.path), ""))
        self.choose = choose.start()
        self.addCleanup(choose.stop)
        warning = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        self.warning = warning.start()
        self.addCleanup(warning.stop)

    def wait(self):
        from dspm.desktop.tasks import OperationDialog

        deadline = time.monotonic() + 5
        while any(d.running for d in self.win.findChildren(OperationDialog)):
            if time.monotonic() > deadline:
                self.fail("另存蓝图超时")
            self.app.processEvents()
            time.sleep(0.003)

    def test_cancel_neither_downloads_nor_charges(self):
        self.choose.return_value = ("", "")
        self.detail._save_as()
        self.arbitration._save_bp(8)
        self.wait()
        names = [c.args[2] for c in self.choose.call_args_list]
        self.assertTrue(names[0].endswith(".txt"))
        self.assertTrue(names[1].endswith(".mecha"))
        self.assertNotIn("/", names[1])
        self.win.api.get_raw.assert_not_called()

    def test_interrupted_write_preserves_original_and_removes_temporary_file(self):
        self.path.write_bytes(b"original")
        write = Path.write_bytes

        def interrupted(path, data):
            write(path, data[:2])
            raise OSError("磁盘空间不足")

        with patch.object(Path, "write_bytes", interrupted):
            self.detail._save_as()
            self.wait()
        self.warning.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b"original")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_file_created_during_download_is_not_overwritten(self):
        def download(_):
            self.path.write_bytes(b"another file")
            return b"blueprint"

        self.win.api.get_raw.side_effect = download
        self.arbitration._save_bp(8)
        self.wait()
        self.win.api.get_raw.assert_called_once_with("/api/blueprints/8/download")
        self.warning.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b"another file")

    def test_new_file_and_confirmed_overwrite(self):
        self.detail._save_as()
        self.wait()
        self.assertEqual(self.path.read_bytes(), b"blueprint")
        self.win.api.get_raw.return_value = b"replacement"
        self.detail._save_as()
        self.wait()
        self.assertEqual(self.path.read_bytes(), b"replacement")
        self.warning.assert_not_called()

    def test_existing_file_edited_during_download_is_preserved(self):
        self.path.write_bytes(b"original")

        def download(_):
            self.path.write_bytes(b"edited while downloading")
            return b"blueprint"

        self.win.api.get_raw.side_effect = download
        self.detail._save_as()
        self.wait()
        self.assertEqual(self.path.read_bytes(), b"edited while downloading")
        self.warning.assert_called_once()

    def test_invalid_destination_is_rejected_before_download(self):
        self.choose.return_value = (str(self.path.parent), "")
        self.detail._save_as()
        self.wait()
        self.win.api.get_raw.assert_not_called()
        self.warning.assert_called_once()
