"""蓝图库备份和恢复，只使用独立临时库和项目自带蓝图。"""

import errno
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from dspm import personal
from dspm.backup import BackupError, create_backup, restore_backup, sqlite_uri
from dspm.importer import import_directory
from dspm.store import Store


class LibraryBackupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "原库 #1"
        self.archive = self.root / "备份.zip"
        self.dest = self.root / "恢复"
        self.store = Store(self.data / "dspm.db")
        self.uid = self.store.create_user("owner", "stored-hash", "管理员", role="admin")

    def import_samples(self):
        src = self.root / "samples"
        src.mkdir()
        for name in ("blueprint1.txt", "blueprint_dyson.txt", "blueprint_mecha.mecha"):
            shutil.copy(Path(__file__).parent / "fixtures" / name, src)
        import_directory(self.store, self.data / "uploads", src, author_id=self.uid)
        return {p.relative_to(self.data).as_posix(): p.read_bytes()
                for p in (self.data / "uploads").iterdir()}

    def test_wal_snapshot_includes_hidden_originals_and_excludes_local_state(self):
        originals = self.import_samples()
        self.assertEqual(len(originals), 3)
        bid = self.store.list_blueprints(kind="mecha")["items"][0]["id"]
        self.store.set_subscription(self.uid, bid, True)
        self.store.set_preview(bid, "preview")
        self.store.update_blueprint(bid, status="hidden")
        self.store.create_session(self.uid, "session-token-secret")
        self.store.set_setting("active_user_id", str(self.uid))
        self.store.set_setting("formal_release_at", "123")
        self.store.audit(self.uid, "local_settings", "local-path-secret")
        for name in ("local.json", "sync_state.json", "desktop_cookies.txt", "uploads/orphan.txt",
                     ".dspm-apply-request.json", "test.log"):
            (self.data / name).write_text("local", encoding="utf-8")

        progress = []
        with self.store.conn() as db:
            db.execute("ALTER TABLE users ADD COLUMN initial_password TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE users SET points=99, initial_password='legacy-pass-secret'")
            db.commit()  # 保持连接打开，让新数据仍在 WAL 中。
            report = create_backup(self.data, self.archive, progress=lambda i, n: progress.append((i, n)))
        self.assertEqual(progress, [(i, 4) for i in range(5)])
        self.assertEqual(self.store.get_user_by_session("session-token-secret")["initial_password"],
                         "legacy-pass-secret")
        with zipfile.ZipFile(self.archive) as zf:
            self.assertEqual(set(zf.namelist()), {"manifest.json", "dspm.db", *originals})
            snapshot = zf.read("dspm.db")
            for secret in (b"legacy-pass-secret", b"session-token-secret", b"local-path-secret"):
                self.assertNotIn(secret, snapshot)
        self.assertEqual(report, {"blueprints": 3, "files": 4,
                                  "bytes": len(snapshot) + sum(map(len, originals.values()))})

        self.dest.mkdir()
        restore_progress = []
        restored = restore_backup(self.archive, self.dest, progress=lambda i, n: restore_progress.append((i, n)))
        self.assertEqual(restored, report)
        self.assertEqual(restore_progress, progress)
        for name, content in originals.items():
            self.assertEqual((self.dest / name).read_bytes(), content)
        db = Store(self.dest / "dspm.db")
        self.assertEqual(db.get_user(self.uid)["password_hash"], "stored-hash")
        self.assertEqual(db.get_user(self.uid)["points"], 99)
        self.assertIsNone(db.get_user_by_session("session-token-secret"))
        self.assertIsNone(db.get_setting("active_user_id"))
        self.assertEqual(db.get_setting("formal_release_at"), "123")
        self.assertTrue(db.is_subscribed(self.uid, bid))
        self.assertEqual(db.get_previews([bid])[bid], "preview")
        self.assertEqual(db.get_blueprint(bid)["status"], "hidden")

    def test_snapshot_not_later_database_determines_files(self):
        def progress(i, n):
            if i == 0:
                self.store.insert_blueprint({"fingerprint": "A" * 32})

        self.assertEqual(create_backup(self.data, self.archive, progress=progress)["blueprints"], 0)
        restore_backup(self.archive, self.dest)
        self.assertFalse(Store(self.dest / "dspm.db").list_blueprints()["items"])
        self.assertTrue((self.dest / "uploads").is_dir())

    def test_exclusive_database_lock_times_out_without_publishing(self):
        # 超时后即释放独占锁，即使重试逻辑发生回归也不会挂住测试。
        with ThreadPoolExecutor(max_workers=1) as pool, self.store.conn() as db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("BEGIN EXCLUSIVE")
            with patch("dspm.backup._LOCK_TIMEOUT", 0):
                job = pool.submit(create_backup, self.data, self.archive)
                with self.assertRaisesRegex(BackupError, "占用"):
                    job.result(timeout=3)
            self.assertFalse(self.archive.exists())
            self.assertFalse(list(self.root.glob(".dspm-*")))
        self.assertEqual(create_backup(self.data, self.archive)["blueprints"], 0)

    def test_favorites_travel_but_history_stays_in_original_library(self):
        self.import_samples()
        bid = self.store.list_blueprints()["items"][0]["id"]
        personal.set_recording(self.store, self.uid, True)
        self.assertTrue(personal.favorite(self.store, self.uid, bid, True))
        self.assertTrue(personal.record_visit(self.store, self.uid, bid))
        marker = b"visitTS1"
        with self.store.conn() as db:
            db.execute("UPDATE blueprint_history SET created_at=?", (int.from_bytes(marker, "big"),))
        create_backup(self.data, self.archive)
        with zipfile.ZipFile(self.archive) as zf:
            snapshot = zf.read("dspm.db")
            self.assertNotIn(marker, snapshot)
            self.assertNotIn(b"record_history:", snapshot)
        restore_backup(self.archive, self.dest)
        restored = Store(self.dest / "dspm.db")
        self.assertEqual(personal.detail_state(restored, self.uid, bid),
                         {"favorited": True, "history_enabled": False, "favorites_enabled": True})
        self.assertEqual(personal.list_personal(restored, self.uid, history=True)["total"], 0)
        self.assertEqual(personal.list_personal(self.store, self.uid, history=True)["total"], 1)

    def test_restore_library_predating_favorites_and_history(self):
        originals = self.import_samples()
        with self.store.conn() as db:
            db.execute("DROP TABLE IF EXISTS user_favorites")
            db.execute("DROP TABLE IF EXISTS user_favorite_pauses")
            db.execute("DROP TABLE IF EXISTS blueprint_history")
        create_backup(self.data, self.archive)
        restore_backup(self.archive, self.dest)
        restored = Store(self.dest / "dspm.db")
        self.assertEqual(restored.list_blueprints()["total"], len(originals))
        bid = restored.list_blueprints()["items"][0]["id"]
        self.assertFalse(personal.record_visit(restored, self.uid, bid))
        self.assertTrue(personal.favorite(restored, self.uid, bid, True))
        for name, content in originals.items():
            self.assertEqual((self.dest / name).read_bytes(), content)

    def test_failed_history_initialization_does_not_publish_restored_library(self):
        create_backup(self.data, self.archive)
        self.dest.mkdir()
        with patch.object(personal, "pause_restored_history", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(BackupError):
                restore_backup(self.archive, self.dest)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertFalse(list(self.root.glob(".dspm-*")))
        restore_backup(self.archive, self.dest)
        self.assertEqual(Store(self.dest / "dspm.db").get_setting(f"record_history:{self.uid}"), "0")

    def test_sqlite_uri_keeps_windows_unc_paths_out_of_authority(self):
        unc = PureWindowsPath(r"\\homepc\share\DSP #1%\dspm.db")
        self.assertEqual(sqlite_uri(unc), "file:////homepc/share/DSP%20%231%25/dspm.db")
        drive = PureWindowsPath(r"C:\DSP #1%\dspm.db")
        self.assertEqual(sqlite_uri(drive), drive.as_uri())

    def test_missing_or_corrupt_original_never_publishes_archive(self):
        originals = self.import_samples()
        name = next(name for name in originals if name.endswith(".mecha"))
        path = self.data / name
        content = originals[name]
        path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
        with self.assertRaisesRegex(BackupError, "指纹"):
            create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        path.unlink()
        with self.assertRaisesRegex(BackupError, "缺失"):
            create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        self.assertFalse(list(self.root.glob(".dspm-*")))

    def test_invalid_database_reference_is_never_used_as_a_path(self):
        self.store.insert_blueprint({"fingerprint": "../" + "F" * 32})
        with self.assertRaisesRegex(BackupError, "文件名"):
            create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_broken_archive_keeps_existing_directory_empty(self):
        self.dest.mkdir()
        self.archive.write_bytes(b"truncated")
        with self.assertRaisesRegex(BackupError, "压缩包"):
            restore_backup(self.archive, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertFalse(list(self.root.glob(".dspm-*")))

    def test_export_without_hardlinks(self):
        originals = self.import_samples()
        with patch("dspm.paths.os.link", side_effect=OSError(errno.ENOTSUP, "unsupported")):
            report = create_backup(self.data, self.archive)
        self.assertEqual(restore_backup(self.archive, self.dest), report)
        for name, content in originals.items():
            self.assertEqual((self.dest / name).read_bytes(), content)

    def test_failed_publish_without_hardlinks_cleans_only_own_placeholder(self):
        with (
            patch("dspm.paths.os.link", side_effect=OSError(errno.EPERM, "unsupported")),
            patch.object(Path, "replace", side_effect=OSError(errno.ENOSPC, "disk full")),
            patch.object(Path, "rename", side_effect=OSError(errno.ENOSPC, "disk full")),
        ):
            with self.assertRaises(BackupError):
                create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        self.assertFalse(list(self.root.glob(".dspm-*")))

        def new_file(i, n):
            if i == n:
                self.archive.write_bytes(b"keep")

        with patch("dspm.paths.os.link", side_effect=OSError(errno.ENOTSUP, "unsupported")):
            with self.assertRaises(BackupError):
                create_backup(self.data, self.archive, progress=new_file)
        self.assertEqual(self.archive.read_bytes(), b"keep")

    def test_protect_existing_files_and_recheck_destination_before_publish(self):
        with self.assertRaises(BackupError):
            create_backup(self.data, self.data / "dspm.db")

        def new_file(i, n):
            if i == n:
                self.archive.write_bytes(b"other")

        with self.assertRaises(BackupError):
            create_backup(self.data, self.archive, progress=new_file)
        self.assertEqual(self.archive.read_bytes(), b"other")
        self.archive.unlink()
        create_backup(self.data, self.archive)
        with self.assertRaises(BackupError):
            restore_backup(self.archive, self.data)
        self.dest.mkdir()

        def concurrent_write(i, n):
            if i == n:
                (self.dest / "user-file").write_bytes(b"keep")

        with self.assertRaises(BackupError):
            restore_backup(self.archive, self.dest, progress=concurrent_write)
        self.assertEqual((self.dest / "user-file").read_bytes(), b"keep")
        self.assertFalse((self.dest / "dspm.db").exists())

    def assert_rejected(self, files):
        with zipfile.ZipFile(self.archive, "w") as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        with self.assertRaises(BackupError):
            restore_backup(self.archive, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse(list(self.root.glob(".dspm-*")))

    def test_archive_paths_digests_version_and_database_file_list(self):
        originals = self.import_samples()
        name = next(iter(originals))
        create_backup(self.data, self.archive)
        with zipfile.ZipFile(self.archive) as zf:
            files = {key: zf.read(key) for key in zf.namelist()}
        for extra in ("../escaped", "uploads/../escaped", "local.json"):
            self.assert_rejected({**files, extra: b"not allowed"})
        self.assertFalse((self.root / "escaped").exists())
        link = zipfile.ZipInfo(name)
        link.external_attr = 0o120777 << 16
        self.assert_rejected({(link if key == name else key): data for key, data in files.items()})
        self.assert_rejected({**files, name: b"x" * len(files[name])})
        self.assert_rejected({**files, "dspm.db": b"x" * len(files["dspm.db"])})
        manifest = json.loads(files["manifest.json"])
        self.assert_rejected({**files, "manifest.json": json.dumps({**manifest, "version": 99})})
        del manifest["files"][name]
        del files[name]
        self.assert_rejected({**files, "manifest.json": json.dumps(manifest)})

    def test_reject_repackaged_database_containing_session(self):
        create_backup(self.data, self.archive)
        with zipfile.ZipFile(self.archive) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            path = self.root / "edited.db"
            path.write_bytes(zf.read("dspm.db"))
        with closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO sessions (token,user_id,created_at,expires_at) VALUES ('old', 1, 1, 2)")
            db.commit()
        data = path.read_bytes()
        manifest["files"]["dspm.db"] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        self.assert_rejected({"manifest.json": json.dumps(manifest), "dspm.db": data})
