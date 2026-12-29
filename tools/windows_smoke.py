"""用临时样例库点击真实 Qt 页面并保存证据。仅显式指定 --shell-links 时打开系统应用。"""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt, QTimer, qVersion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QScrollArea

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dspm.desktop.api import ApiClient
from dspm.desktop.app import MainWindow
from dspm.desktop.theme import apply_theme
from dspm.desktop.widgets import BlueprintCard
from dspm.server import create_server

SAMPLE_NAME = "星海蓝图测试一号"
BILI_UID = "999999999999999"
URL = "https://space.bilibili.com/" + BILI_UID


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def powershell(script, **variables):
    """只在 Windows 上探测本次测试指定的目标，不采集系统窗口内容。"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                    "$ErrorActionPreference = 'Stop'\n" + script],
                   env={**os.environ, **variables}, check=True, timeout=55)


def check_exe(exe, data_dir):
    # 使用独立目录。只关闭此次启动的进程，绝不按名称终止其他实例。
    powershell(r"""
        $p = Start-Process -FilePath $env:DSPM_SMOKE_EXE -PassThru -ArgumentList @(
            '--data-dir', ('"' + $env:DSPM_SMOKE_DATA + '"'))
        try {
            $null = $p.Handle  # 保存进程句柄，退出后仍可读取 ExitCode。
            for ($i = 0; $i -lt 120; $i++) {
                $p.Refresh()
                if ($p.HasExited) { throw 'App closed before the main window appeared' }
                if ($p.MainWindowHandle -ne 0 -and $p.MainWindowTitle.StartsWith('DSP ') -and
                    (Test-Path "$env:DSPM_SMOKE_DATA\dspm.db") -and $p.Responding) {
                    if (-not $p.CloseMainWindow() -or -not $p.WaitForExit(10000) -or $p.ExitCode -ne 0) {
                        throw 'App did not close normally'
                    }
                    exit 0
                }
                Start-Sleep -Milliseconds 250
            }
            throw 'No responsive main window'
        } finally {
            if (-not $p.HasExited) { $p.Kill() }
        }
    """, DSPM_SMOKE_EXE=str(exe.resolve(strict=True)), DSPM_SMOKE_DATA=str(data_dir))


def check_browser():
    # 在一次性的 Windows 运行器上，检查传到系统浏览器的实际 URL，不要求外站可联网。
    powershell(r"""
        for ($i = 0; $i -lt 25; $i++) {
            $browsers = Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe' OR Name='firefox.exe'"
            if ($browsers | Where-Object { $_.CommandLine -like "*$env:DSPM_SMOKE_URL*" }) {
                exit 0
            }
            Start-Sleep -Milliseconds 400
        }
        throw 'The browser launch URL could not be verified'
    """, DSPM_SMOKE_URL=URL)


def check_directory(folder):
    powershell(r"""
        $shell = New-Object -ComObject Shell.Application
        for ($i = 0; $i -lt 25; $i++) {
            foreach ($window in $shell.Windows()) {
                try { $url = $window.LocationURL } catch { continue }
                if ($url -and ([uri]$url).LocalPath.TrimEnd('\') -eq $env:DSPM_SMOKE_DIR) {
                    $window.Quit()
                    exit 0
                }
            }
            Start-Sleep -Milliseconds 400
        }
        throw 'Explorer did not reach the test folder'
    """, DSPM_SMOKE_DIR=str(folder.resolve()))


def exercise(window, uid, output, shell_links, checks):
    dialogs = []

    def dismiss_error():
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QMessageBox) and widget.isVisible():
                dialogs.append(widget.windowTitle())
                widget.reject()

    guard = QTimer(window)
    guard.timeout.connect(dismiss_error)
    guard.start(100)

    def ready(page):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            # 等待回环 HTTP 时让出执行权，避免 Qt 等待函数占住后台 Python 线程。
            QApplication.processEvents()
            time.sleep(0.005)
            require(not dialogs, f"Unexpected dialog: {dialogs}")
            if (window.stack.currentWidget() is page
                    and not getattr(getattr(page, "request", None), "loading", False)):
                return
        raise RuntimeError(f"Page not ready: {type(page).__name__}")

    def click(widget):
        if isinstance(widget, str):
            items = [b for b in window.stack.currentWidget().findChildren(QPushButton)
                     if b.isVisible() and widget in b.text()]
            require(len(items) == 1, f"Expected one visible button: {widget}")
            widget = items[0]
        parent = widget.parentWidget()
        while parent:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget)
            parent = parent.parentWidget()
        QTest.qWait(40)
        require(widget.isEnabled() and widget.visibleRegion().contains(widget.rect().center()),
                f"Unreachable control: {widget.objectName()}")
        QTest.mouseClick(widget, Qt.LeftButton)
        QTest.qWait(30)
        require(not dialogs, f"Unexpected dialog: {dialogs}")

    def snapshot(name):
        # 异步加载完成后，等下一轮布局事件定位标签和分页控件。
        QTest.qWait(120)
        require(window.grab().save(str(output / (name + ".png"))), "Screenshot failed")
        checks.append(name)
        print("OK", name, flush=True)

    window.announcement.stop()
    window.resize(1120, 720)
    window.show()
    catalog = window.catalog_page
    ready(catalog)
    snapshot("01-catalog")
    cards = catalog.scroll.widget().findChildren(BlueprintCard)
    require(catalog.width() == 916 and len(cards) == 3
            and catalog.scroll.horizontalScrollBar().maximum() == 0, "Small window layout")
    require(len({c.y() for c in cards}) == 1, "Expected one row with three cards")
    sidebar = window.sidebar
    badge = sidebar.sponsor_badge
    require(sidebar.uname.text() == SAMPLE_NAME and badge.isVisible()
            and sidebar.uname.geometry().bottom() < badge.y()
            and badge.width() >= badge.sizeHint().width()
            and sidebar.contentsRect().contains(badge.geometry()), "Clipped name or sponsor badge")
    checks.append("eight-character-name-and-badge")
    click(cards[0])
    ready(window.detail_page)
    click("查看作者主页")
    profile = window.profile_page
    ready(profile)
    require(profile.uid == uid and profile.active_tab == 0, "Unexpected author")
    checks.append("detail-to-author")
    bar = profile.scroll.widget().tabBar()
    QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(1).center())
    ready(profile)
    require(profile.active_tab == 1, "Could not switch profile tab")
    click(window.sidebar.nav_buttons["settings"])
    ready(window.settings_page)
    snapshot("02-settings")
    click("我的个人主页")
    ready(profile)
    require(profile.uid == uid and profile.active_tab == 0, "Profile did not return to overview")
    snapshot("03-profile")
    if shell_links:
        click("复制链接")
        require(QApplication.clipboard().text() == URL, "Copied URL does not match the UID")
        checks.append("clipboard-url")
        click("space.bilibili.com/")
        check_browser()
        checks.append("browser-url")
    click("去设置里编辑")
    ready(window.settings_page)
    checks.append("profile-to-settings")
    if shell_links:
        click("打开数据目录")
        check_directory(window.data_dir)
        checks.append("explorer-directory")
    click(window.sidebar.nav_buttons["personal"])
    personal = window.personal_page
    ready(personal)
    require(personal.allow_favorites.isChecked(), "Favorites disabled for new account")
    snapshot("04-favorites")
    click(personal.tabs[1])
    ready(personal)
    require(personal.recording.isChecked(), "History disabled for new account")
    snapshot("05-history")


def run_ui(data, args, checks):
    token = secrets.token_urlsafe()
    server = create_server(data, port=0, desktop_token=token, auto_sync=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api = ApiClient(f"http://127.0.0.1:{server.server_port}", desktop_token=token)
        uid = api.setup_admin("sample", SAMPLE_NAME, secrets.token_urlsafe())["user"]["id"]
        api.post("/api/account/profile", {"bilibili_uid": BILI_UID})
        store = server.app.store
        store.set_sponsor(uid, True)
        for index, title in enumerate(("钛合金生产线", "引力矩阵生产线", "太阳帆生产线")):
            store.insert_blueprint({"fingerprint": f"{index:064x}", "title": title,
                                    "author_id": uid, "uploader_id": uid, "author_name": SAMPLE_NAME,
                                    "price": 0, "buildings": 120 + index, "category": "生产线"})
        window = MainWindow(api, server.app, data)
        try:
            exercise(window, uid, args.output, args.shell_links, checks)
        finally:
            window.close()
            QThreadPool.globalInstance().waitForDone(10000)
    finally:
        server.app.stop()
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exe", type=Path, help="用临时数据目录验证独立的 Windows EXE")
    parser.add_argument("--shell-links", action="store_true",
                        help="仅限一次性 Windows 运行器，实际打开网页和资源管理器并验证目标")
    args = parser.parse_args()
    if (args.exe or args.shell_links) and sys.platform != "win32":
        parser.error("--exe and --shell-links require Windows")
    if args.shell_links and os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        parser.error("--shell-links requires a disposable GitHub-hosted runner")
    args.output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)
    report = {"system": platform.system(), "python": platform.python_version(),
              "qt": qVersion(), "platform": app.platformName(), "passed": [], "complete": False}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            os.environ.update(DSPM_DATA=str(root / "data"), DSP_GAME_DIR=str(root / "game"), DSPM_UPDATE_URL="")
            if args.exe:
                require(app.platformName() == "windows", "Expected native Windows Qt")
                check_exe(args.exe, root / "packaged")
                report["passed"].append("packaged-exe")
            run_ui(root / "data", args, report["passed"])
            report["complete"] = True
    finally:
        (args.output / "checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
