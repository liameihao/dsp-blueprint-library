"""重复导入时，保留已有资料，仅补回可确认的缺失原件。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspm import cli, paths
from dspm.importer import import_directory
from dspm.store import Store

FIX = Path(__file__).parent / "fixtures"


class ImportRecoveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.uploads = self.root / "uploads"
        self.store = Store(self.root / "dspm.db")
        self.uid = self.store.create_user("admin", "unused", "原作者", role="admin")
        report = import_directory(self.store, self.uploads, FIX, author_id=self.uid)
        self.assertEqual(report["imported"], 5)
        self.originals = {p: p.read_bytes() for p in self.uploads.iterdir()}

    def test_restore_all_three_kinds_and_keep_metadata(self):
        bid = self.store.list_blueprints(kind="mecha")["items"][0]["id"]
        self.store.update_blueprint(bid, title="保留的标题", status="hidden", price=0)
        self.store.set_preview(bid, "preview")
        before = self.store.get_blueprint(bid)
        self.uploads.rename(self.root / "旧原件")
        report = import_directory(self.store, self.uploads, FIX, author_name="其他人")
        self.assertEqual(report["skipped_existing"], 0)
        self.assertEqual(report["repaired"], 5)
        self.assertEqual(report["invalid"], 0)
        self.assertEqual(report["imported"], 0)
        self.assertEqual(self.store.get_blueprint(bid), before)
        self.assertEqual(self.store.get_previews([bid])[bid], "preview")
        self.assertEqual({p: p.read_bytes() for p in self.uploads.iterdir()}, self.originals)
        again = import_directory(self.store, self.uploads, FIX)
        self.assertEqual((again["repaired"], again["skipped_existing"]), (0, 5))

    def test_conflicts_reported_without_preventing_recovery_of_other_originals(self):
        changed, empty, missing, directory, _ = self.originals
        changed.write_bytes(b"x" * len(self.originals[changed]))
        empty.write_bytes(b"")
        missing.unlink()
        directory.unlink()
        directory.mkdir()
        with redirect_stdout(io.StringIO()) as output:
            code = cli.main(["import-dir", str(FIX), "--data-dir", str(self.root)])
        self.assertEqual(code, 1)
        report = json.loads(output.getvalue())
        self.assertEqual((report["invalid"], report["repaired"], report["skipped_existing"]), (3, 1, 1))
        self.assertEqual(len(report["errors"]), 3)
        self.assertEqual(missing.read_bytes(), self.originals[missing])
        self.assertEqual(changed.read_bytes(), b"x" * len(self.originals[changed]))
        self.assertEqual(empty.read_bytes(), b"")
        self.assertTrue(directory.is_dir())

    def test_mismatched_metadata_never_recreates_wrong_file(self):
        mecha = next(p for p in self.originals if p.suffix == ".mecha")
        mecha.unlink()
        with self.store.conn() as db:
            db.execute("UPDATE blueprints SET kind='factory' WHERE fingerprint=?", (mecha.stem,))
        report = import_directory(self.store, self.uploads, FIX)
        self.assertEqual(report["invalid"], 1)
        self.assertFalse(mecha.exists())
        self.assertFalse(mecha.with_suffix(".txt").exists())

    def test_concurrent_creation_and_existing_tmp_are_not_overwritten(self):
        missing = next(iter(self.originals))
        missing.unlink()
        old_tmp = missing.with_name(missing.name + ".tmp")
        old_tmp.write_bytes(b"keep")
        publish = paths.publish_new_file

        def create_first(src, dest):
            if dest == missing:
                dest.write_bytes(b"another file")
            publish(src, dest)

        with patch.object(paths, "publish_new_file", side_effect=create_first):
            report = import_directory(self.store, self.uploads, FIX)
        self.assertEqual(report["invalid"], 1)
        self.assertEqual(missing.read_bytes(), b"another file")
        self.assertEqual(old_tmp.read_bytes(), b"keep")

    def test_redirected_upload_directory_is_not_written(self):
        other = self.root / "other"
        other.mkdir()
        self.uploads.rename(self.root / "old")
        try:
            self.uploads.symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest("当前系统不能创建目录链接")
        report = import_directory(self.store, self.uploads, FIX)
        self.assertEqual(report["invalid"], 5)
        self.assertFalse(list(other.iterdir()))

    def test_first_import_also_refuses_conflicting_files(self):
        other = self.root / "new-library"
        other.mkdir()
        store = Store(other / "dspm.db")
        uploads = other / "uploads"
        uploads.mkdir()
        existing = uploads / next(iter(self.originals)).name
        existing.write_bytes(b"keep")
        report = import_directory(store, uploads, FIX)
        self.assertEqual((report["invalid"], report["imported"]), (1, 4))
        self.assertEqual(existing.read_bytes(), b"keep")
