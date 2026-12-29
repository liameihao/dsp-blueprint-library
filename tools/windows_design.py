"""用固定样例在 Windows 原生 Qt 窗口采集基线和设计预览，不访问游戏、服务器或真实账号。"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

BASELINE = "0fa897d8d32f3e473a15381ae39c6a69eff871b7"
SCRIPT = Path(__file__).resolve()
SOURCE = SCRIPT.parents[1]
NAME = "星海蓝图设计工坊"
ERROR = "示例错误，蓝图库暂时无法连接，请稍后重试。"


class SampleApi:
    """两个版本复用相同的内存数据，保留页面本身的异步请求与重试。"""

    fail = False
    user = dict(id=1, username="orbit", display_name=NAME, level=2, sponsor_active=True,
                points=1260, author_exp=860, bio="分享紧凑型产线与星际物流方案。", bilibili_uid="999999999999999")
    cards = [
        dict(id=1, title="赤道物流枢纽与引力矩阵全自动生产线", kind="factory", category="生产线",
             price=0, buildings=3264, rating_count=127, avg_rating=4.9, use_count=14829),
        dict(id=2, title="金色晨星 · 双层球壳", kind="dyson_sphere", category="双层球",
             price=12, rating_count=39, avg_rating=4.8, use_count=2684),
        dict(id=3, title="伊卡洛斯 · 深海巡航", kind="mecha", category="机甲外观",
             price=3, rating_count=0, use_count=76),
    ]
    stats = dict(blueprints=3, users=86, subscriptions=723, uses=17589, followers=68, following=12,
                 rating_count=166, avg_rating=4.9)

    def me(self):
        return {"user": self.user}

    def get(self, path):
        if path == "/api/tag-views":
            tags = "有增产剂 无增产剂 有密铺 无密铺 新手 物流 电力 黑盒 研究 太阳帆 火箭 光子 蓝糖 白糖 战斗 戴森球 机甲外观"
            return {"views": [dict(id=i, name=t, criteria={"tag": t}) for i, t in enumerate(tags.split(), 1)]}
        if path == "/api/users/1":
            return dict(user=self.user, stats=self.stats, blueprints=self.items())
        return {}

    def items(self, q=""):
        return [dict(card, author_id=1, author_name=NAME, author_sponsor_active=True)
                for card in self.cards if q in card["title"]]

    def list_blueprints(self, *, q, page_size, **params):
        if self.fail:
            raise RuntimeError(ERROR)
        items = self.items(q)
        return dict(items=items, total=len(items), page_size=page_size, stats=self.stats)


def capture(data, output, version):
    from PySide6.QtCore import QSize, QThreadPool, Qt, qVersion
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QScrollArea
    from dspm.desktop.app import MainWindow
    from dspm.desktop.theme import apply_theme
    from dspm.desktop.widgets import BlueprintCard

    app = QApplication([])
    assert app.platformName() == "windows"
    apply_theme(app)
    data.mkdir()
    api = SampleApi()
    window = MainWindow(api, SimpleNamespace(local_enabled=False, stop=lambda: None), data)
    scale = float(os.environ["QT_SCALE_FACTOR"])
    images = []

    def ready(page):
        deadline = time.monotonic() + 12
        while getattr(getattr(page, "request", None), "loading", False):
            assert time.monotonic() < deadline, "页面加载超时"
            app.processEvents()
            time.sleep(0.005)
        QTest.qWait(160)
        assert window.stack.currentWidget() is page and window.size() == QSize(1120, 720)
        assert all(s.horizontalScrollBar().maximum() == 0 for s in page.findChildren(QScrollArea) if s.isVisible())

    def snapshot(scene):
        # 只抓应用客户区。设置页关闭本机功能，并在落盘前检查控件中没有临时路径。
        for kind in (QLineEdit, QLabel):
            assert all(data.parent.name.casefold() not in w.text().casefold() for w in window.findChildren(kind))
        image = window.grab()
        if abs(image.devicePixelRatio() - scale) > 0.001:
            raise RuntimeError(f"界面对照需先将 Windows 显示缩放设为 100%。"
                               f"当前 Qt 像素比 {image.devicePixelRatio()}，预期 {scale}。")
        assert image.size() == QSize(round(1120 * scale), round(720 * scale))
        name = f"design-{version}-{scene}.png"
        if not image.save(str(output / name)):
            raise RuntimeError(f"无法保存 {name}")
        images.append(name)

    def action(widget, text):
        btn, = [b for b in widget.findChildren(QPushButton) if text in b.text() and b.isVisible()]
        assert btn.isEnabled() and btn.visibleRegion().contains(btn.rect().center())
        return btn

    def scenes():
        window.announcement.stop()
        window.resize(1120, 720)
        window.show()
        window.activateWindow()
        catalog, bar = window.catalog_page, window.sidebar
        ready(catalog)
        cards = catalog.scroll.widget().findChildren(BlueprintCard)
        assert catalog.width() == 916 and len(cards) == 3 and len({c.y() for c in cards}) == 1
        assert all(catalog.scroll.viewport().rect().contains(c.geometry()) for c in cards)
        badge = bar.sponsor_badge
        assert bar.uname.text() == NAME and badge.isVisible() and bar.admin_btn.isVisible()
        assert bar.uname.geometry().bottom() < badge.y() and badge.width() >= badge.sizeHint().width()
        assert bar.contentsRect().contains(badge.geometry())
        focus = bar.nav_buttons["personal" if scale == 1.5 else "catalog"]
        focus.setFocus(Qt.TabFocusReason)
        assert window.focusWidget() is focus and bar.nav_buttons["catalog"].property("active")
        if scale == 1.5:
            snapshot("catalog-150")
            return
        snapshot("catalog")

        catalog.search.setText("极地油田")
        catalog.search.returnPressed.emit()
        ready(catalog)
        action(catalog.scroll.widget(), "重置筛选")
        snapshot("empty")
        api.fail = True
        catalog.refresh()
        ready(catalog)
        host = catalog.scroll.widget()
        assert any(w.text() == ERROR and w.textFormat() == Qt.PlainText for w in host.findChildren(QLabel))
        retry = action(host, "重新加载")
        snapshot("error")
        api.fail = False
        retry.click()
        ready(catalog)
        assert catalog.search.text() == "极地油田"
        action(catalog.scroll.widget(), "重置筛选").click()
        ready(catalog)
        assert len(catalog.scroll.widget().findChildren(BlueprintCard)) == 3

        bar.nav_buttons["settings"].click()
        settings = window.settings_page
        ready(settings)
        edit, = [w for w in settings.findChildren(QLineEdit) if w.accessibleName() == "昵称"]
        assert edit.text() == NAME and not edit.isReadOnly()
        edit.setFocus(Qt.TabFocusReason)
        edit.selectAll()
        snapshot("settings")
        action(settings, "我的个人主页").click()
        profile = window.profile_page
        ready(profile)
        assert profile.uid == 1 and profile.active_tab == 0
        assert profile.scroll.widget().findChild(QPushButton, "profileFollowing").isVisible()
        snapshot("profile")
        profile.back_button.click()
        ready(settings)

    try:
        scenes()
        print(json.dumps(dict(version=version, qt=qVersion(), scale=scale, images=images)))
    finally:
        window.close()
        QThreadPool.globalInstance().waitForDone(10000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("此检查仅在 Windows 运行。")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=SOURCE, text=True).strip()
    runs = []
    with tempfile.TemporaryDirectory(prefix="dsp-design-") as tmp:
        root = Path(tmp).resolve()
        archive, old = root / "baseline.zip", root / "baseline"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASELINE,
                        "dspm", "dspbp", "assets"], cwd=SOURCE, check=True, timeout=60)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(old)
        runner = ("import runpy,sys; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); "
                  "runpy.run_path(sys.argv[1])['capture'](Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])")
        for version, src in (("before", old), ("after", SOURCE)):
            for scale in ("1", "1.5"):
                data = root / f"{version}-{scale}"
                home = str(root)
                env = dict(os.environ, HOME=home, USERPROFILE=home, TEMP=home, TMP=home, APPDATA=home,
                           LOCALAPPDATA=home, DSPM_DATA=str(data), DSP_GAME_DIR="", DSPM_UPDATE_URL="",
                           QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR=scale, QT_SCALE_FACTOR_ROUNDING_POLICY="PassThrough")
                report = subprocess.check_output(
                    [sys.executable, "-I", "-B", "-X", "utf8", "-c", runner, str(SCRIPT),
                     str(data), str(output), version], cwd=src, env=env, timeout=75, encoding="utf-8")
                runs.append(json.loads(report))
    summary = dict(complete=True, baseline=BASELINE, current=head, platform="windows",
                   logical_size=[1120, 720], sample="固定内存样例，含模拟连接失败", runs=runs)
    (output / "design.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
