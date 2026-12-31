"""仅在整合分支交叉验证临时账号、头像与个人云备份。"""

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from dspm import beta_server
from dspm.desktop import cloud
from dspm.desktop.api import ApiClient
from tests.original_samples import original_sample


class IntegratedTrialTest(unittest.TestCase):
    def test_cloud_files_and_avatars_follow_only_their_beta_account(self):
        with tempfile.TemporaryDirectory() as root, beta_server._trial(5, 2, 0) as (srv, folder, _):
            thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                with patch.object(sys, "_dspm_edition", "user", create=True):
                    api = ApiClient(f"http://127.0.0.1:{srv.server_port}", remote=True)

                    def login(index):
                        info = json.loads((folder / f"user-{index:03d}.json").read_text(encoding="utf-8"))
                        return api.login(info["username"], info["password"])["user"]["id"]

                    try:
                        first = login(1)
                        self.assertEqual(api.post("/api/me/cloud/library", {"expected_user_id": first}), {"count": 0})
                        api.post("/api/account/avatar", {"avatar": "default:8"})
                        source = Path(root) / "临时蓝图.txt"
                        source.write_bytes(original_sample()[1])
                        cloud.backup(api, first, files=[source])
                        item, = cloud.entries(api, first)
                        self.assertFalse(item["reference"])
                        api.logout()
                        other = login(2)
                        self.assertEqual(cloud.entries(api, other), [])
                        api.logout()
                        self.assertEqual(login(1), first)
                        self.assertEqual(api.me()["user"]["avatar"], "default:8")
                        dest = Path(root) / "新电脑"
                        dest.mkdir()
                        for _ in range(2):
                            cloud.restore(api, first, [item], dest)
                        copy, = dest.iterdir()
                        self.assertEqual(copy.read_bytes(), source.read_bytes())
                    finally:
                        api.close()
            finally:
                srv.shutdown()
                thread.join()
        self.assertFalse(folder.parent.exists())
