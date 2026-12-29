"""桌面登录凭据的存盘选择和离线退出，不启动服务。"""

import tempfile
import unittest
from http.cookiejar import Cookie
from pathlib import Path
from unittest.mock import patch

from dspm.desktop.api import ApiClient, ApiError


class DesktopSessionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "desktop_cookies.txt"
        self.api = self.client()

    def client(self):
        return ApiClient("http://127.0.0.1:1234", str(self.path))

    def sign_in(self):
        self.api.jar.set_cookie(Cookie(
            0, "sid", "test_session", None, False, "127.0.0.1", False, False,
            "/", True, False, None, True, None, None, {}))
        self.api.save_cookies()
        self.assertEqual(len(self.client().jar), 1)

    def test_login_without_remember_never_saves_new_session(self):
        self.sign_in()
        with patch.object(self.api, "post", return_value={"user": {"id": 7}}), \
                patch.object(self.api, "save_cookies") as save:
            self.api.login("sample", "unused", remember=False)
        save.assert_not_called()
        self.assertEqual(len(self.api.jar), 1)
        self.assertEqual(len(self.client().jar), 0)
        self.assertFalse(self.path.exists())

    def test_logout_clears_memory_and_disk_even_if_service_is_down(self):
        self.sign_in()
        with patch.object(self.api.opener, "open", side_effect=TimeoutError()):
            self.api.logout()
        self.assertEqual(len(self.api.jar), 0)
        self.assertEqual(len(self.client().jar), 0)
        self.assertIn("未能确认", self.api.session_warning)

    def test_unwritable_cookie_path_is_reported(self):
        self.sign_in()
        with patch.object(self.api, "post", side_effect=ApiError("无法连接")), \
                patch.object(Path, "unlink", side_effect=PermissionError):
            self.api.logout()
        self.assertFalse(len(self.api.jar))
        self.assertIn("未能清除", self.api.session_warning)
