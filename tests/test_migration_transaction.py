"""本机目录迁移与撤销的配置一致性、跨账号文件归属。"""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspm import cli, config, migrate, paths, server, sync
from dspm.kinds import upload_path
from tests.original_samples import original_sample
from tests.test_paths_migrate import make_fake_game


class MigrationTransactionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.game, self.docs, self.old = make_fake_game(self.base)
        self.data = self.base / "data"
        self.new = self.base / "new"
        self.dest = self.new / paths.GAME_DIR_NAME
        self.app = server.App(self.data, auto_sync=False)
        self.db = self.app.store
        self.uid = self.db.create_user("user", "unused", "作者")
        self.req = {"user": self.db.get_user(self.uid),
                    "body": {"new_docs_root": str(self.new), "ignore_running_game": True}}
        config.save_local_config(self.data, {
            "game_dir": str(self.game), "manual_blueprint_dir": str(self.old / "Blueprint")})
        self.bid, self.file = self.subscribe("factory")
        self.sync(self.uid)

    def sync(self, uid):
        return sync.sync_subscriptions(self.db, uid, data_dir=self.data)

    def subscribe(self, kind):
        fp, payload = original_sample(kind)
        bid = self.db.insert_blueprint({"kind": kind, "fingerprint": fp, "size_bytes": len(payload)})
        upload_path(self.app.upload_dir, fp, kind).write_bytes(payload)
        self.db.set_subscription(self.uid, bid, True)
        return bid, sync.target_path(self.db.get_blueprint(bid), self.old / "Blueprint")

    def snapshot(self):
        files = (paths.path_txt_path(self.game), self.data / config.LOCAL_CONFIG_FILE,
                 self.data / migrate.UNDO_FILENAME, self.data / sync.STATE_FILE)
        return {p: p.read_bytes() for p in files if p.exists()}

    def test_failed_undo_record_restores_original_settings_and_keeps_both_copies(self):
        paths.path_txt_path(self.game).write_text(str(self.docs), encoding="utf-16")
        (self.data / migrate.UNDO_FILENAME).write_bytes(b'{"previous":true}')
        before = self.snapshot()
        with patch.object(migrate, "save_undo_record", side_effect=OSError("磁盘满")):
            with self.assertRaises(server.ApiError) as raised:
                server.api_local_migrate(self.app, self.req)
        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(self.snapshot(), before)
        for directory in (self.old, self.dest):
            self.assertEqual((directory / "Save" / "s1.sav").read_bytes(), b"save-data")

    def test_cli_failure_restores_sync_state_and_removes_new_undo_record(self):
        before = self.snapshot()
        with patch.object(config, "save_local_config", side_effect=OSError("设置只读")):
            with redirect_stdout(io.StringIO()):
                code = cli.main(["migrate", "--data-dir", str(self.data),
                                 "--to", str(self.new), "--ignore-running"])
        self.assertEqual(code, 1)
        self.assertEqual(self.snapshot(), before)

    def test_undo_failure_keeps_new_settings_and_is_retryable(self):
        server.api_local_migrate(self.app, self.req)
        before = self.snapshot()
        with patch.object(config, "save_local_config", side_effect=OSError("设置只读")):
            with self.assertRaises(server.ApiError):
                server.api_local_migrate_undo(self.app, self.req)
        self.assertEqual(self.snapshot(), before)
        server.api_local_migrate_undo(self.app, self.req)
        self.assertEqual(paths.read_path_txt(self.game), str(self.docs))
        self.assertEqual(sync.get_locations(self.data)["manual_blueprint_dir"], str(self.old / "Blueprint"))
        self.assertIsNone(migrate.load_undo_record(self.data))
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertEqual(len(self.sync(self.uid)["removed"]), 1)
        self.assertTrue((self.dest / self.file.relative_to(self.old)).is_file())

    def test_undo_does_not_discard_a_new_manual_sync_location(self):
        migrate.migrate_with_undo(self.game, self.new, self.data, ignore_running_game=True)
        manual = self.base / "another-directory"
        manual.mkdir()
        sync.update_local_settings(self.data, manual_blueprint_dir=str(manual))
        before = self.snapshot()
        with self.assertRaises(migrate.MigrationError):
            migrate.undo_last_migration(self.game, self.data, ignore_running_game=True)
        self.assertEqual(self.snapshot(), before)
        sync.update_local_settings(self.data, manual_blueprint_dir="")
        migrate.undo_last_migration(self.game, self.data, ignore_running_game=True)
        self.assertEqual(sync.get_locations(self.data)["manual_blueprint_dir"], str(self.old / "Blueprint"))

    def test_undo_only_accepts_the_original_game_config_backup(self):
        report = migrate.migrate_with_undo(self.game, self.new, self.data, ignore_running_game=True)
        record = migrate.load_undo_record(self.data)
        misplaced = self.base / Path(report.path_backup).name
        misplaced.write_bytes(Path(report.path_backup).read_bytes())
        record["path_backup"] = str(misplaced)
        (self.data / migrate.UNDO_FILENAME).write_text(json.dumps(record), encoding="utf-8")
        before = self.snapshot()
        with self.assertRaises(migrate.MigrationError):
            migrate.undo_last_migration(self.game, self.data, ignore_running_game=True)
        self.assertEqual(self.snapshot(), before)

    def test_ownership_follows_shared_copies_but_not_edits_or_preexisting_files(self):
        other = self.db.create_user("other", "unused", "另一账号")
        self.db.set_subscription(other, self.bid, True)
        self.sync(other)
        mecha, edited = self.subscribe("mecha")
        sphere, existing = self.subscribe("dyson_sphere")
        existing.parent.mkdir(parents=True)
        existing.write_bytes(original_sample("dyson_sphere")[1])
        self.sync(self.uid)
        edited.write_bytes(b"modified")
        server.api_local_migrate(self.app, self.req)
        target = self.dest / self.file.relative_to(self.old)
        for bid in (self.bid, mecha, sphere):
            self.db.set_subscription(self.uid, bid, False)
        self.assertFalse(self.sync(self.uid)["removed"])
        self.assertTrue(target.exists())
        self.db.set_subscription(other, self.bid, False)
        self.assertEqual(len(self.sync(other)["removed"]), 1)
        self.assertFalse(target.exists())
        self.assertEqual(self.file.read_bytes(), original_sample()[1])
        for src in (edited, existing):
            self.assertEqual((self.dest / src.relative_to(self.old)).read_bytes(), src.read_bytes())

    def test_post_migration_sync_failure_does_not_report_a_failed_move(self):
        with patch.object(sync, "sync_subscriptions", side_effect=OSError("原件不可读")):
            result = server.api_local_migrate(self.app, self.req)
            self.assertEqual(result["sync_error"], "原件不可读")
            self.assertEqual(Path(result["location"]["blueprint_dir"]), self.dest / "Blueprint")
            self.assertIsNone(server.api_local_status(self.app, self.req)["last_sync"])
            undo = server.api_local_migrate_undo(self.app, self.req)
            self.assertEqual(undo["sync_error"], "原件不可读")
            self.assertEqual(Path(undo["location"]["blueprint_dir"]), self.old / "Blueprint")

    def test_migration_does_not_claim_legacy_copy(self):
        state = self.data / sync.STATE_FILE
        data = json.loads(state.read_text(encoding="utf-8"))
        item = next(iter(data["states"].values()))["items"][str(self.bid)]
        del item["managed"], item["sha256"]
        item.pop("fingerprint_verified", None)
        state.write_text(json.dumps(data), encoding="utf-8")
        server.api_local_migrate(self.app, self.req)
        self.db.set_subscription(self.uid, self.bid, False)
        self.assertFalse(self.sync(self.uid)["removed"])
        self.assertEqual((self.dest / self.file.relative_to(self.old)).read_bytes(), original_sample()[1])

    def test_same_size_corruption_does_not_transfer_ownership(self):
        before = self.snapshot()
        copy = shutil.copy2

        def bad_copy(src, dst):
            result = copy(src, dst)
            if Path(src) == self.file:
                data = Path(src).read_bytes()
                Path(dst).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            return result

        with patch.object(shutil, "copy2", side_effect=bad_copy):
            with self.assertRaises(server.ApiError):
                server.api_local_migrate(self.app, self.req)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.file.read_bytes(), original_sample()[1])
