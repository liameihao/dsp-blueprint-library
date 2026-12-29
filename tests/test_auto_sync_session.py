"""后台同步必须有有效会话。显式 CLI 同步仍按指定账号执行。"""

import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import patch

from dspm import cli, config, server, sync
from tests.original_samples import original_sample


class AutoSyncSessionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.data = root / "data"
        self.bpdir = root / "Blueprint"
        self.bpdir.mkdir()
        config.save_local_config(self.data, {
            "game_dir": str(root / "game"), "manual_blueprint_dir": str(self.bpdir)})
        self.app = server.App(self.data)
        self.db = self.app.store
        self.uid = self.db.create_user("player", "unused", "玩家")

    def activate(self, uid, token, ttl=3600):
        self.db.create_session(uid, token, ttl)
        self.db.set_setting("active_user_id", str(uid))

    def tick(self):
        # 实际执行一轮自动同步，不等待定时器，不启动 HTTP 服务。
        with (patch.object(self.app._stop, "wait", side_effect=[False, True]),
              patch.object(self.app, "log_error", side_effect=AssertionError)):
            self.app._sync_loop()

    def test_logout_stops_background_sync_but_allows_explicit_cli(self):
        fp, original = original_sample()
        (self.app.upload_dir / f"{fp}.txt").write_bytes(original)
        bid = self.db.insert_blueprint({"fingerprint": fp, "size_bytes": len(original)})
        target = sync.target_path(self.db.get_blueprint(bid), self.bpdir)
        self.db.set_subscription(self.uid, bid, True)
        self.activate(self.uid, "last")
        server.api_logout(self.app, {"token": "last"})
        self.assertIsNone(self.db.get_setting("active_user_id"))
        self.tick()
        self.assertFalse(target.exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["sync", "--username", "player", "--data-dir", str(self.data)]), 0)
        self.assertEqual(target.read_bytes(), original)
        self.assertIsNone(self.db.get_setting("active_user_id"))

    def test_legacy_active_user_without_valid_session_is_ignored(self):
        self.activate(self.uid, "expired", ttl=-1)
        with patch.object(sync, "sync_subscriptions") as run:
            self.tick()
            self.db.delete_other_sessions(self.uid)
            self.tick()
            run.assert_not_called()

    def test_other_account_logout_and_second_session_keep_current_sync(self):
        other = self.db.create_user("other", "unused", "另一账号")
        self.activate(other, "other")
        self.activate(self.uid, "first")
        self.activate(self.uid, "second")
        self.activate(self.uid, "expired", ttl=-1)
        server.api_logout(self.app, {"token": "other"})
        server.api_logout(self.app, {"token": "first"})
        with patch.object(sync, "sync_subscriptions") as run:
            self.tick()
            run.assert_called_once_with(self.db, self.uid, data_dir=self.data)
            server.api_logout(self.app, {"token": "second"})
            self.assertIsNone(self.db.get_setting("active_user_id"))
            self.tick()
            self.assertEqual(run.call_count, 1)

    def test_logout_waits_for_in_progress_sync(self):
        self.activate(self.uid, "active")
        started, finish, logout_started = Event(), Event(), Event()

        def sync_files(*args, **kwargs):
            started.set()
            self.assertTrue(finish.wait(5))

        def logout():
            logout_started.set()
            server.api_logout(self.app, {"token": "active"})

        with (patch.object(sync, "sync_subscriptions", side_effect=sync_files) as run,
              ThreadPoolExecutor(max_workers=2) as pool):
            task = pool.submit(self.tick)
            self.assertTrue(started.wait(5))
            signout = pool.submit(logout)
            try:
                self.assertTrue(logout_started.wait(5))
                with self.assertRaises(TimeoutError):
                    signout.result(timeout=0.1)
            finally:
                finish.set()
            task.result(timeout=5)
            signout.result(timeout=5)
            self.tick()
            self.assertEqual(run.call_count, 1)
