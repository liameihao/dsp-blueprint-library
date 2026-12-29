"""桌面程序用的 API 客户端（连的是同进程里起的本地 HTTP 服务）。"""

from __future__ import annotations

import http.client
import http.cookiejar
import json
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.data = data or {}


class _LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 内置 API 没有重定向，禁止把本机请求转交到其他服务。
        return None


class ApiClient:
    def __init__(self, base_url: str, cookie_path: str | None = None, *, desktop_token: str = ""):
        self.base = base_url.rstrip("/")
        self.cookie_path = cookie_path
        self._desktop_token = desktop_token
        self.session_warning = ''
        self.jar = http.cookiejar.LWPCookieJar(cookie_path) if cookie_path else http.cookiejar.CookieJar()
        if cookie_path:
            try:
                self.jar.load(ignore_discard=True)
            except Exception:
                pass
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if desktop_token:
            handlers.extend([urllib.request.ProxyHandler({}), _LocalOnly()])
        self.opener = urllib.request.build_opener(*handlers)

    def _open(self, request, timeout):
        if self._desktop_token:
            request.add_unredirected_header("X-DSPM-Desktop", self._desktop_token)
        return self.opener.open(request, timeout=timeout)

    def save_cookies(self) -> None:
        self.session_warning = ""
        if not self.cookie_path:
            return
        path = Path(self.cookie_path)
        try:
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                saved = Path(tmp) / "cookies"
                self.jar.save(str(saved), ignore_discard=True)
                saved.replace(path)
        except OSError:
            self.forget_saved_cookies()
            if not self.session_warning:
                self.session_warning = "登录状态无法保存，下次启动请重新登录。"

    def forget_saved_cookies(self) -> None:
        """只清除存盘的凭据，本次登录的内存会话仍可使用。"""
        self.session_warning = ""
        if self.cookie_path:
            try:
                Path(self.cookie_path).unlink(missing_ok=True)
            except OSError:
                self.session_warning = "本机登录文件未能清除。请检查数据目录权限后重试。"

    def request(self, method: str, path: str, body=None, *, timeout: float = 120.0):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self._open(req, timeout=timeout) as r:
                raw = r.read()
                ctype = r.headers.get("Content-Type", "").lower()
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                j = json.loads(raw.decode("utf-8"))
                if not isinstance(j, dict):
                    j = {}
            except Exception:
                j = {"error": raw.decode("utf-8", "replace")[:500]}
            raise ApiError(j.get("error") or f"出错了（{e.code}）", e.code, j) from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上本地服务：{e.reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError(f"本地服务连接中断：{exc}") from exc
        if "application/json" in ctype:
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError) as exc:
                raise ApiError("本地服务返回的数据不完整，请刷新后重试。") from exc
        return raw.decode("utf-8", "replace")

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body: dict | None = None, **kw):
        return self.request("POST", path, {} if body is None else body, **kw)

    def delete(self, path: str, body: dict | None = None, **kw):
        return self.request("DELETE", path, {} if body is None else body, **kw)

    def get_raw(self, path: str) -> bytes:
        req = urllib.request.Request(self.base + path, method="GET")
        try:
            with self._open(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                j = json.loads(e.read().decode("utf-8"))
                raise ApiError(j.get("error") or str(e), e.code, j) from None
            except ApiError:
                raise
            except Exception:
                raise ApiError(f"下载失败（{e.code}）", e.code) from None
        except urllib.error.URLError as e:
            raise ApiError(f"连不上本地服务：{e.reason}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError(f"本地服务连接中断：{exc}") from exc

    # ----- 几个常用的小封装（其余直接 request） -----

    def me(self) -> dict:
        return self.get("/api/me")

    def login(self, username: str, password: str, *, remember: bool = True) -> dict:
        r = self.post("/api/login", {"username": username, "password": password})
        if remember:
            self.save_cookies()
        else:
            self.forget_saved_cookies()
        return r

    def register(self, username: str, display_name: str, password: str) -> dict:
        r = self.post("/api/register", {
            "username": username, "display_name": display_name, "password": password})
        self.save_cookies()
        return r

    def setup_admin(self, username: str, display_name: str, password: str) -> dict:
        r = self.post("/api/setup", {
            "username": username, "display_name": display_name, "password": password})
        self.save_cookies()
        return r

    def logout(self) -> None:
        try:
            result = self.post("/api/logout", {})
            offline = not isinstance(result, dict) or result.get("ok") is not True
        except ApiError:
            offline = True
        finally:
            self.jar.clear()
            self.forget_saved_cookies()
        if offline:
            self.session_warning = "已退出本次登录，未能确认服务端会话失效。" + self.session_warning

    def blueprint(self, bp_id: int) -> dict:
        return self.get(f"/api/blueprints/{bp_id}")["blueprint"]

    def list_blueprints(self, **params) -> dict:
        clean = {k: v for k, v in params.items() if v not in ("", None)}
        qs = urllib.parse.urlencode(clean)
        return self.get("/api/blueprints" + ("?" + qs if qs else ""))
