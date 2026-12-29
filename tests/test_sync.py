"""用隔离数据库和独立游戏目录检查同步边界。"""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspm import cli, config, paths, sync
from dspm.kinds import upload_path
from dspm.store import Store
from tests.original_samples import original_sample


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bpdir = self.root / "Blueprint"
        self.db = Store(self.root / "dspm.db")
        fp, self.original = original_sample()
        self.src = upload_path(self.root / "uploads", fp, "factory")
        self.src.parent.mkdir()
        self.src.write_bytes(self.original)
        self.uid = self.db.create_user("user", "unused", "player")
        self.bid = self.db.insert_blueprint({"fingerprint": fp, "size_bytes": len(self.original)})
        self.db.set_subscription(self.uid, self.bid, True)
        self.file = Path(self.sync()["installed"][0]["path"])

    def sync(self, uid=None):
        return sync.sync_subscriptions(self.db, uid or self.uid, data_dir=self.root,
                                       blueprint_dir=self.bpdir)

    @staticmethod
    def damage(data):
        i = len(data) // 2
        return data[:i] + bytes([data[i] ^ 1]) + data[i + 1:]

    def test_first_install_checks_all_kinds_even_if_size_matches(self):
        uid = self.db.create_user("new", "unused", "新账号")
        self.bpdir = self.root / "fresh" / "Blueprint"
        originals = {}
        for kind in ("factory", "dyson_sphere", "mecha"):
            fp, data = original_sample(kind)
            bid = self.bid if kind == "factory" else self.db.insert_blueprint({
                "fingerprint": fp, "kind": kind, "size_bytes": len(data)})
            self.db.set_subscription(uid, bid, True)
            path = upload_path(self.root / "uploads", fp, kind)
            path.write_bytes(self.damage(data))
            originals[path] = data
        report = self.sync(uid)
        self.assertEqual(len(report["errors"]), 3)
        self.assertFalse(report["installed"])
        self.assertEqual(report["usage_recorded"], 0)
        self.assertFalse(any(p.is_file() for p in self.bpdir.parent.rglob("*")))
        for path, data in originals.items():
            path.write_bytes(data)
        self.assertEqual(len(self.sync(uid)["installed"]), 3)

    def make_unverified_legacy_record(self):
        state = self.root / sync.STATE_FILE
        data = json.loads(state.read_text(encoding="utf-8"))
        item = next(iter(data["states"].values()))["items"][str(self.bid)]
        damaged = self.damage(self.original)
        item.pop("fingerprint_verified", None)
        item["sha256"] = hashlib.sha256(damaged).hexdigest()
        state.write_text(json.dumps(data), encoding="utf-8")
        self.src.write_bytes(damaged)
        return damaged

    def test_upgrade_verifies_untrusted_historical_digest_before_reinstall(self):
        self.make_unverified_legacy_record()
        self.file.unlink()
        self.assertTrue(self.sync()["errors"])
        self.assertFalse(self.file.exists())
        self.src.write_bytes(self.original)
        self.assertEqual(len(self.sync()["installed"]), 1)
        self.assertEqual(self.file.read_bytes(), self.original)
        with patch.object(sync, "read_original", wraps=sync.read_original) as read:
            self.assertEqual(self.sync()["unchanged"], 1)
            self.assertEqual(read.call_args.kwargs["verified_sha256"], hashlib.sha256(self.original).hexdigest())

    def test_last_unsubscribe_keeps_legacy_copy_with_unverified_corruption(self):
        damaged = self.make_unverified_legacy_record()
        self.file.write_bytes(damaged)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertTrue(self.sync()["preserved"])
        self.assertEqual(self.file.read_bytes(), damaged)

    def test_changing_unit_preserves_directory_and_damaged_settings(self):
        config.save_local_config(self.root, {"manual_blueprint_dir": str(self.bpdir)})
        sync.update_local_settings(self.root, unit_pref="sec")
        self.assertEqual(sync.get_locations(self.root)["blueprint_dir"], str(self.bpdir))
        cfg = self.root / config.LOCAL_CONFIG_FILE
        cfg.write_bytes(b'{"game_dir":')
        with self.assertRaises(ValueError):
            sync.update_local_settings(self.root, unit_pref="min")
        self.assertEqual(cfg.read_bytes(), b'{"game_dir":')

    def test_last_report_belongs_to_one_account_and_directory(self):
        config.save_local_config(self.root, {"manual_blueprint_dir": str(self.bpdir)})
        self.src.unlink()
        report = self.sync()
        self.assertTrue(report["missing_source"])
        self.assertEqual(sync.sync_status(self.root, self.uid)["last_sync"], report)
        self.assertIsNone(sync.sync_status(self.root, self.uid + 1)["last_sync"])
        self.assertIsNone(sync.sync_status(self.root).get("last_sync"))
        other = self.root / "other"
        other.mkdir()
        config.save_local_config(self.root, {"manual_blueprint_dir": str(other)})
        self.assertIsNone(sync.sync_status(self.root, self.uid)["last_sync"])

    def test_missing_unreadable_and_hidden_are_not_unsubscribed(self):
        self.src.unlink()
        self.assertEqual(len(self.sync()["missing_source"]), 1)
        self.src.write_bytes(self.original)
        with patch.object(sync, "read_original", side_effect=PermissionError):
            self.assertEqual(len(self.sync()["errors"]), 1)
        self.db.update_blueprint(self.bid, status="hidden")
        self.assertFalse(self.sync()["removed"])
        self.assertEqual(self.file.read_bytes(), self.original)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertEqual(len(self.sync()["removed"]), 1)
        self.assertFalse(self.file.exists())

    def test_shared_file_removed_only_after_last_unsubscribe(self):
        other = self.db.create_user("other", "unused", "player2")
        self.db.set_subscription(other, self.bid, True)
        self.assertEqual(self.sync(other)["unchanged"], 1)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertEqual(len(self.sync()["preserved"]), 1)
        self.assertTrue(self.file.exists())
        self.db.set_subscription(other, self.bid, False)
        self.assertEqual(len(self.sync(other)["removed"]), 1)
        self.assertFalse(self.file.exists())

    def test_first_sync_failure_of_second_account_keeps_only_local_copy(self):
        other = self.db.create_user("other", "unused", "另一账号")
        self.db.set_subscription(other, self.bid, True)
        self.src.unlink()
        self.assertTrue(self.sync(other)["missing_source"])
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertTrue(self.sync()["preserved"])
        self.assertEqual(self.file.read_bytes(), self.original)
        self.src.write_bytes(self.original)
        self.assertEqual(self.sync(other)["unchanged"], 1)
        self.db.set_subscription(other, self.bid, False)
        self.assertEqual(len(self.sync(other)["removed"]), 1)
        self.assertFalse(self.file.exists())

    def test_existing_copy_stays_unmanaged_across_accounts_and_refreshes(self):
        self.bpdir = self.root / "other" / "Blueprint"
        existing = self.bpdir / sync.SYNC_DIR_NAME / self.file.name
        existing.parent.mkdir(parents=True)
        existing.write_bytes(self.src.read_bytes())
        other = self.db.create_user("other", "unused", "player2")
        self.db.set_subscription(other, self.bid, True)
        for uid in (self.uid, other, self.uid):
            self.assertEqual(self.sync(uid)["unchanged"], 1)
        for uid in (self.uid, other):
            self.db.set_subscription(uid, self.bid, False)
            self.assertFalse(self.sync(uid)["removed"])
        self.assertEqual(existing.read_bytes(), self.original)

    def test_legacy_copy_without_ownership_is_not_claimed_or_removed(self):
        state = self.root / sync.STATE_FILE
        data = json.loads(state.read_text(encoding="utf-8"))
        item = next(iter(data["states"].values()))["items"][str(self.bid)]
        item.pop("managed", None)
        item.pop("sha256")
        item.pop("fingerprint_verified", None)
        state.write_text(json.dumps(data), encoding="utf-8")
        self.sync()
        self.db.set_subscription(self.uid, self.bid, False)
        report = self.sync()
        self.assertFalse(report["removed"])
        self.assertEqual(len(report["preserved"]), 1)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_shared_copy_is_identified_by_physical_directory(self):
        other = self.db.create_user("other", "unused", "player2")
        self.db.set_subscription(other, self.bid, True)
        alias = self.bpdir / ".." / self.bpdir.name
        sync.sync_subscriptions(self.db, other, data_dir=self.root, blueprint_dir=alias)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertFalse(self.sync()["removed"])
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_relinked_blueprint_directory_cannot_transfer_file_ownership(self):
        moved = self.bpdir.rename(self.root / "old")
        other = self.root / "other"
        local = other / sync.SYNC_DIR_NAME / self.file.name
        local.parent.mkdir(parents=True)
        local.write_bytes(self.original)
        try:
            self.bpdir.symlink_to(other, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.sync()["unchanged"], 1)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertTrue(self.sync()["preserved"])
        self.assertEqual(local.read_bytes(), self.original)
        self.assertEqual((moved / sync.SYNC_DIR_NAME / self.file.name).read_bytes(), self.original)

    def test_invalid_config_never_writes_to_default_directory(self):
        fallback = self.root / "fallback"
        cfg = self.root / config.LOCAL_CONFIG_FILE
        with patch.object(paths, "documents_dir", return_value=fallback), \
                patch.object(paths, "find_game_dir", return_value=None):
            for raw in (b'{"game_dir":', b'{"manual_blueprint_dir":42}'):
                cfg.write_bytes(raw)
                with self.subTest(raw=raw), self.assertRaises(OSError):
                    sync.sync_subscriptions(self.db, self.uid, data_dir=self.root)
                self.assertEqual(cfg.read_bytes(), raw)
                self.assertFalse(fallback.exists())

    def test_malformed_items_stop_sync_before_writing(self):
        state = self.root / sync.STATE_FILE
        data = json.loads(state.read_text(encoding="utf-8"))
        next(iter(data["states"].values()))["items"] = []
        before = json.dumps(data).encode()
        state.write_bytes(before)
        with self.assertRaises(OSError):
            self.sync()
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_account_mismatch_never_exposes_or_removes_another_users_copy(self):
        other = self.db.create_user("other", "unused", "另一账号")
        config.save_local_config(self.root, {"manual_blueprint_dir": str(self.bpdir)})
        state = self.root / sync.STATE_FILE
        data = json.loads(state.read_bytes())
        previous = data["states"].pop(sync._key(self.bpdir, self.uid))
        data["states"][sync._key(self.bpdir, other)] = previous
        before = json.dumps(data).encode()
        state.write_bytes(before)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertIsNone(sync.sync_status(self.root, other)["last_sync"])
        with self.assertRaises(OSError):
            self.sync(other)
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_invalid_directory_setting_does_not_damage_local_config(self):
        previous = {"manual_blueprint_dir": str(self.bpdir), "unit_pref": "sec"}
        config.save_local_config(self.root, previous)
        for changes in ({"game_dir": "bad\x00dir"}, {"manual_blueprint_dir": "."}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                sync.update_local_settings(self.root, **changes)
            self.assertEqual(config.load_local_config(self.root), previous)

    def test_windows_device_names_with_extensions(self):
        for name in ("CON .txt", "com¹.txt", "Lpt².cfg", "conout$.txt"):
            with self.subTest(name=name):
                self.assertEqual(sync.safe_file_name(name), "_" + name)
        self.assertEqual(sync.safe_file_name("蓝图.COM1"), "蓝图.COM1")

    def test_unreadable_game_config_never_falls_back_to_documents(self):
        game = self.root / "game"
        paths.path_txt_path(game).mkdir(parents=True)
        fallback = self.root / "文档"
        config.save_local_config(self.root, {"game_dir": str(game)})
        with patch.object(paths, "documents_dir", return_value=fallback):
            with self.assertRaises(OSError):
                sync.sync_subscriptions(self.db, self.uid, data_dir=self.root)
        self.assertFalse(fallback.exists())

    def test_damaged_origin_is_not_reinstalled(self):
        self.file.unlink()
        self.src.write_bytes(self.damage(self.original))
        self.assertTrue(self.sync()["errors"])
        self.assertFalse(self.file.exists())

    def test_long_chinese_name_keeps_fingerprint_and_suffix(self):
        fp, payload = original_sample("mecha")
        bp = {"title": "蓝" * 60, "author_name": "名" * 30,
              "fingerprint": fp, "kind": "mecha"}
        name = sync.sync_filename(bp)
        self.assertLessEqual(len(name.encode("utf-8")), 255)
        self.assertTrue(name.startswith("[订阅] "))
        self.assertTrue(name.endswith(f"[{fp[:8]}].mecha"))
        (self.root / name).write_bytes(payload)

    def test_empty_source_is_not_installed_and_can_be_retried(self):
        self.file.unlink()
        self.src.write_bytes(b"")
        report = self.sync()
        self.assertEqual(len(report["errors"]), 1)
        self.assertFalse(report["installed"])
        self.assertEqual(report["usage_recorded"], 0)
        self.assertFalse(self.file.exists())
        self.src.write_bytes(self.original)
        self.assertEqual(len(self.sync()["installed"]), 1)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_install_does_not_overwrite_existing_temporary_files(self):
        self.file.unlink()
        existing = [self.file.with_name(self.file.name + ".tmp"), self.root / (sync.STATE_FILE + ".tmp")]
        for path in existing:
            path.write_bytes(b"keep")
        self.assertEqual(len(self.sync()["installed"]), 1)
        for path in existing:
            self.assertEqual(path.read_bytes(), b"keep")

    def test_file_created_while_installing_stays_untouched(self):
        self.file.unlink()
        write = paths.replace_file

        def concurrent_write(path, content, **kwargs):
            if path == self.file:
                self.file.write_bytes(b"keep")
            write(path, content, **kwargs)

        with patch.object(paths, "replace_file", side_effect=concurrent_write):
            report = self.sync()
        self.assertFalse(report["installed"])
        self.assertEqual(self.file.read_bytes(), b"keep")

    def test_last_unsubscribe_keeps_the_only_remaining_good_copy(self):
        self.db.set_subscription(self.uid, self.bid, False)
        self.src.unlink()
        report = self.sync()
        self.assertTrue(report["preserved"])
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_last_unsubscribe_checks_the_current_original_not_only_old_digest(self):
        self.db.set_subscription(self.uid, self.bid, False)
        self.src.write_bytes(self.damage(self.original))
        report = self.sync()
        self.assertTrue(report["preserved"])
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_edits_during_original_verification_are_not_deleted(self):
        self.db.set_subscription(self.uid, self.bid, False)
        read = sync.read_original

        def edit_while_checking(*args, **kwargs):
            data = read(*args, **kwargs)
            self.file.write_bytes(b"new local version")
            return data

        with patch.object(sync, "read_original", side_effect=edit_while_checking):
            report = self.sync()
        self.assertFalse(report["removed"])
        self.assertTrue(report["preserved"])
        self.assertEqual(self.file.read_bytes(), b"new local version")

    def test_subscription_during_original_verification_keeps_shared_copy(self):
        other = self.db.create_user("other", "unused", "另一账号")
        self.db.set_subscription(self.uid, self.bid, False)
        read = sync.read_original

        def subscribe_while_checking(*args, **kwargs):
            self.db.set_subscription(other, self.bid, True)
            return read(*args, **kwargs)

        with patch.object(sync, "read_original", side_effect=subscribe_while_checking):
            self.assertTrue(self.sync()["preserved"])
        self.assertEqual(self.file.read_bytes(), self.original)
        self.db.set_subscription(other, self.bid, False)
        self.assertEqual(len(self.sync(other)["removed"]), 1)

    def test_local_replacement_after_content_check_survives_unsubscribe(self):
        self.db.set_subscription(self.uid, self.bid, False)
        read = Path.read_bytes

        def replace_after_read(path):
            contents = read(path)
            if path == self.file:
                paths.replace_file(path, b"my edit")
            return contents

        with patch.object(Path, "read_bytes", replace_after_read):
            self.assertTrue(self.sync()["preserved"])
        self.assertEqual(self.file.read_bytes(), b"my edit")

    def test_local_edits_survive_refresh_and_unsubscribe(self):
        self.file.write_bytes(b"edited")
        self.assertEqual(len(self.sync()["preserved"]), 1)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertEqual(len(self.sync()["preserved"]), 1)
        self.assertEqual(self.file.read_bytes(), b"edited")

    def test_cli_reports_missing_or_invalid_source_but_allows_preserved_edits(self):
        config.save_local_config(self.root, {"manual_blueprint_dir": str(self.bpdir)})
        args = ["sync", "--username", "user", "--data-dir", str(self.root)]
        self.src.unlink()
        self.file.write_bytes(b"edited")
        for source, field, code in ((None, "missing_source", 1), (b"", "errors", 1),
                                    (self.original, "preserved", 0)):
            if source is not None:
                self.src.write_bytes(source)
            with self.subTest(field=field), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(args), code)
                self.assertTrue(json.loads(out.getvalue())[field])
        self.assertEqual(self.file.read_bytes(), b"edited")
