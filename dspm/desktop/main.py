"""桌面程序入口：起本地服务 → 开 Qt 窗口。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from .. import auth, dysonmod
from ..config import get_data_dir
from ..server import create_server
from .api import ApiClient
from .app import MainWindow
from .library import check_library
from .theme import apply_theme


def main(argv=None) -> int:
    try:
        return _main(argv)
    except Exception:
        # 窗口版没控制台，崩了至少留下个日志
        try:
            import tempfile
            Path(tempfile.gettempdir()).joinpath("dspm-desktop-crash.log").write_text(
                traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="dspm-desktop", description="戴森球计划蓝图管理平台 · 桌面版")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--port", type=int, default=0, help="本地服务端口，默认自动选空闲端口")
    args = parser.parse_args(argv)

    data_dir = get_data_dir(args.data_dir)
    app = QApplication(sys.argv)
    app.setApplicationName("DSP蓝图库")
    app.setApplicationDisplayName("戴森球计划蓝图管理平台")
    apply_theme(app)

    previous = None
    while True:
        try:
            if previous is not None:
                check_library(data_dir)
            status, next_data_dir = _run_library(app, data_dir, args.port)
        except (OSError, sqlite3.Error, ValueError) as exc:
            if previous is None:
                raise
            if data_dir == previous:
                QMessageBox.warning(None, "原库也无法打开", f"{exc}\n\n请确认目录可用后再启动。\n{previous}")
                return 1
            QMessageBox.warning(None, "无法切换蓝图库", f"{exc}\n\n将重新打开原库。\n{previous}")
            data_dir = previous  # 回退也必须打开已有的库，不能自动创建空库。
            continue
        if next_data_dir is None:
            return status
        previous, data_dir = data_dir, next_data_dir


def _run_library(app, data_dir: Path, port: int) -> tuple[int, Path | None]:
    """切换到恢复副本前先关闭当前服务，客户端、登录状态和本机路径均按库隔离。"""
    # 每次启动及切换库均重新生成，只在同一进程的客户端和服务端之间传递。
    desktop_token = auth.new_token()
    srv = create_server(data_dir, host="127.0.0.1", port=port, desktop_token=desktop_token,
                        local_enabled=True, auto_sync=False, sync_interval=20.0)
    threading.Thread(target=srv.serve_forever, daemon=True, name="dspm-local-http").start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        api = ApiClient(base, cookie_path=str(data_dir / "desktop_cookies.txt"), desktop_token=desktop_token)
        win = MainWindow(api, srv.app, data_dir)
        dysonmod.init_protocol_dir(data_dir)
        win.show()
        status = app.exec()
        win.deleteLater()
        return status, win.next_data_dir
    finally:
        srv.app.stop()
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
