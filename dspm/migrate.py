"""把戴森球计划的数据目录（含 Blueprint）搬到新位置，并改 path.txt。

为什么是整套目录：游戏的 Configs\\path.txt 换的是“文档根”，游戏会去
``<path.txt 的值>\\Dyson Sphere Program`` 下面找 Blueprint、Save、Customize
等所有数据。只搬 Blueprint 会让游戏以为存档没了。所以这里整套搬。

安全规则：
  1. 游戏开着就不动；
  2. 目标目录不能已有 ``Dyson Sphere Program``（避免覆盖）；
  3. 先复制，按相对路径逐个核对大小和摘要；
  4. 备份 path.txt 再改，改完回读校验；
  5. 切换失败先恢复原配置，恢复失败则保留两份数据供检查；
  6. 保留旧目录。删除旧数据或配置备份后，可能无法自动撤销。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config, sync
from .paths import (
    GAME_DIR_NAME,
    BlueprintLocation,
    backup_and_write_path_txt,
    backup_path_file,
    is_game_running,
    is_link_or_junction,
    path_txt_path,
    read_path_txt,
    replace_file,
    resolve_blueprint_dir,
)


class MigrationError(Exception):
    """迁移没做（或做失败）。消息是给用户看的大白话。"""


@dataclass
class MigrationReport:
    old_docs_root: str
    old_blueprint_dir: str
    new_docs_root: str
    new_blueprint_dir: str
    data_root_name: str
    files: int
    bytes: int
    path_file: str
    path_backup: str = ""
    old_kept: bool = True
    manual_blueprint_dir: str = ""


def _looks_empty(path: Path) -> bool:
    try:
        return next(path.iterdir(), None) is None
    except OSError:
        return False


def _has_data_files(path: Path) -> bool:
    """发现首个数据文件就停止，空子目录和 .DS_Store 等不算。"""
    return any(not name.startswith(".") for _, _, names in os.walk(path) for name in names)


def _inventory(root: Path) -> dict[str, tuple[int, str]]:
    """逐文件核对，避免等长损坏、无法读取或链接指向其他目录时仍切换。"""
    def fail(exc):
        raise exc

    if is_link_or_junction(root):
        raise OSError(f"发现链接，请先核对实际数据位置：{root}")
    files = {}
    for directory, dirs, names in os.walk(root, onerror=fail):
        for name in dirs + names:
            path = Path(directory) / name
            if is_link_or_junction(path):
                raise OSError(f"发现链接，请先核对实际数据位置：{path}")
        for name in names:
            path = Path(directory) / name
            if not path.is_file():
                raise OSError(f"不是可复制的普通文件：{path}")
            digest = hashlib.sha256()
            with path.open("rb") as f:
                while chunk := f.read(1024 * 1024):
                    digest.update(chunk)
                files[path.relative_to(root).as_posix()] = (f.tell(), digest.hexdigest())
    return files


def _save_digests(root: Path) -> dict[str, str]:
    saves = root / "Save"
    if not saves.is_dir():
        return {}
    return {name: digest for name, (_, digest) in _inventory(saves).items()
            if not Path(name).name.startswith(".")}


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _check_game_closed(message: str) -> None:
    try:
        if is_game_running(strict=True):
            raise MigrationError(message)
    except OSError as exc:
        raise MigrationError(str(exc)) from exc


def migrate_blueprint_dir(
    game_dir: str | os.PathLike,
    new_docs_root: str | os.PathLike,
    *,
    documents_root: str | os.PathLike | None = None,
    manual_blueprint_dir: str | os.PathLike | None = None,
    ignore_running_game: bool = False,
) -> MigrationReport:
    """把当前生效的数据目录复制到 new_docs_root 下并切换 path.txt。

    new_docs_root 就是以后写进 path.txt 的那个目录；真正的数据目录是
    ``<new_docs_root>\\Dyson Sphere Program``。
    """
    game = Path(game_dir)
    new_docs = Path(new_docs_root).expanduser().absolute()
    if not game.is_dir():
        raise MigrationError(f"游戏目录不存在：{game}")

    if not ignore_running_game:
        _check_game_closed("游戏正在运行，先把游戏关了再迁移（不然游戏可能把文件写回去）。")

    try:
        loc: BlueprintLocation = resolve_blueprint_dir(
            game, documents_root=documents_root, strict=True)
    except OSError as exc:
        raise MigrationError(f"无法确认原游戏数据位置：{exc}") from exc
    if manual_blueprint_dir and Path(manual_blueprint_dir).resolve() != Path(loc.blueprint_dir).resolve():
        raise MigrationError("手动蓝图目录与游戏目录不一致。请先核对存档位置并清空手动蓝图目录设置。")
    old_data = Path(loc.data_root)
    old_docs = Path(loc.docs_root)
    if not old_data.is_dir():
        raise MigrationError(f"当前的数据目录不存在：{old_data}")

    new_data = new_docs / GAME_DIR_NAME
    if new_data.resolve() == old_data.resolve():
        raise MigrationError("新位置和现在的位置一样，不用搬。")
    if _is_within(new_data, old_data) or _is_within(old_data, new_data):
        raise MigrationError("目标目录和当前数据目录互相套着，会搬出套娃。换一个不嵌套的位置。")

    # 盘存得下吗（留一点余量）
    try:
        if is_link_or_junction(new_data):
            raise MigrationError(f"目标数据目录是链接，请先核对实际数据位置：{new_data}")
        if new_data.exists() and not _looks_empty(new_data):
            raise MigrationError(f"目标目录里已经有内容了：{new_data}\n换个空目录。")
        original = _inventory(old_data)
    except OSError as exc:
        raise MigrationError(f"无法读取原目录，未迁移：{exc}") from exc
    files = len(original)
    total = sum(size for size, _ in original.values())
    try:
        new_docs.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(new_docs).free
        needed = total + 16 * 1024 * 1024
        if free < needed:
            raise MigrationError(
                f"目标盘空间不够：要 {total / 1024 ** 3:.2f} GB，还剩 {free / 1024 ** 3:.2f} GB。")
    except OSError as exc:
        raise MigrationError(f"目标目录写不了：{new_docs}（{exc}）") from exc

    pf = path_txt_path(game)
    copied = False
    try:
        before = pf.read_bytes() if pf.exists() else None
        # 先复制到同卷临时目录。复制中断只清理暂存文件，原目录和配置不动。
        with tempfile.TemporaryDirectory(dir=new_docs, prefix=".dspm-") as stage:
            staged = Path(stage) / GAME_DIR_NAME
            shutil.copytree(old_data, staged, symlinks=True, copy_function=shutil.copy2)
            if _inventory(staged) != original:
                raise MigrationError("复制后文件列表或内容不一致，未切换目录。")
            if _inventory(old_data) != original:
                raise MigrationError("复制期间原目录已有改动，未切换目录。请暂停写入后重试。")
            if not ignore_running_game:
                _check_game_closed("复制期间游戏已启动，未切换目录。请关闭游戏再迁移。")
            if is_link_or_junction(new_data):
                raise MigrationError("目标数据目录已变为链接，未切换目录。")
            if new_data.exists():
                new_data.rmdir()  # 只允许替换空目录
            staged.rename(new_data)
            copied = True

        backup = backup_and_write_path_txt(game, str(new_docs)) or ""
        loc2 = resolve_blueprint_dir(game, documents_root=documents_root, strict=True)
        if Path(loc2.blueprint_dir).resolve() != (new_data / "Blueprint").resolve():
            raise MigrationError("path.txt 写完以后回读，生效目录不是新位置。")
    except Exception as exc:
        if copied:
            try:
                replace_file(pf, before)
            except OSError as rollback:
                raise MigrationError(f"配置恢复失败，已保留两份数据。请核对 {pf}：{rollback}") from exc
            try:
                if _inventory(old_data) != original or _inventory(new_data) != original:
                    raise MigrationError("原目录或新目录已有改动，已还原配置并保留两份数据。") from exc
                shutil.rmtree(new_data)
            except OSError as cleanup:
                raise MigrationError(f"配置已还原，请核对新目录 {new_data}：{cleanup}") from exc
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError(f"迁移失败：{exc}") from exc

    return MigrationReport(
        old_docs_root=str(old_docs),
        old_blueprint_dir=loc.blueprint_dir,
        new_docs_root=str(new_docs),
        new_blueprint_dir=str(new_data / "Blueprint"),
        data_root_name=GAME_DIR_NAME,
        files=files,
        bytes=total,
        path_file=str(pf),
        path_backup=backup,
        old_kept=True,
        manual_blueprint_dir=str(manual_blueprint_dir or ""),
    )


def report_to_dict(report: MigrationReport) -> dict:
    return asdict(report)


UNDO_FILENAME = "last_migration_undo.json"


def load_undo_record(data_dir) -> dict | None:
    p = Path(data_dir) / UNDO_FILENAME
    try:
        rec = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    return rec if isinstance(rec, dict) else None


def save_undo_record(data_dir, report: MigrationReport, *,
                     old_path_text: str | None = None,
                     old_manual_blueprint_dir: str = "") -> None:
    """迁移成功后留一条“怎么撤回”的记录。只保留最近一次。"""
    data = asdict(report)
    saves = _save_digests(Path(report.new_docs_root) / GAME_DIR_NAME)
    data.update({
        "old_path_text": old_path_text,
        "old_manual_blueprint_dir": old_manual_blueprint_dir or "",
        "had_saves": bool(saves),
        "save_digests": saves,
        "recorded_at": int(time.time()),
    })
    p = Path(data_dir) / UNDO_FILENAME
    p.parent.mkdir(parents=True, exist_ok=True)
    replace_file(p, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))


def _file_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextmanager
def _migration_files(game_dir, data_dir: Path):
    """将游戏路径、本机设置、撤销记录和订阅归属作为一次变更提交。"""
    files = (path_txt_path(game_dir), data_dir / config.LOCAL_CONFIG_FILE,
             data_dir / UNDO_FILENAME, data_dir / sync.STATE_FILE)
    try:
        with sync.local_file_lock(data_dir):
            before = {p: _file_bytes(p) for p in files}
            cfg = config.load_local_config(data_dir, strict=True)
            previous = cfg.copy()
            try:
                yield cfg
                if cfg != previous:
                    config.save_local_config(data_dir, cfg)
            except Exception as exc:
                # 完整复制后若写入设置失败，保留两份游戏数据，仅还原配置与记录。
                failures = []
                for path, content in before.items():
                    try:
                        if _file_bytes(path) != content:
                            replace_file(path, content)
                    except OSError as err:
                        failures.append(f"{path}（{err}）")
                if failures:
                    raise MigrationError("恢复配置失败，请核对：" + "、".join(failures)) from exc
                raise
    except MigrationError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MigrationError(f"未切换游戏数据目录，请检查本机配置及同步记录：{exc}") from exc


def migrate_with_undo(game_dir, new_docs_root, data_dir, *,
                      ignore_running_game: bool = False) -> MigrationReport:
    """命令行与桌面共用的完整迁移操作。"""
    data = Path(data_dir)
    game = Path(game_dir).expanduser().resolve()
    with _migration_files(game, data) as cfg:
        detected = sync.get_locations(data).get("game_detected")
        manual = cfg.get("manual_blueprint_dir") or ""
        old_path = read_path_txt(game, strict=True)
        report = migrate_blueprint_dir(game, new_docs_root, manual_blueprint_dir=manual,
                                       ignore_running_game=ignore_running_game)
        save_undo_record(data, report, old_path_text=old_path, old_manual_blueprint_dir=manual)
        sync.copy_migrated_states(data, Path(manual or report.old_blueprint_dir),
                                  Path(report.new_blueprint_dir))
        if manual:
            cfg["manual_blueprint_dir"] = ""
        # 显式指定的游戏目录也要能被下次同步和撤销找到。
        if not detected or Path(detected).resolve() != game:
            cfg["game_dir"] = str(game)
        return report


def undo_last_migration(game_dir, data_dir, *, ignore_running_game: bool = False) -> dict:
    """把 path.txt 改回上一次迁移之前的位置。

    不搬文件、不删新位置的数据：新位置留在那儿，只是游戏不再用它。
    """
    data = Path(data_dir)
    with _migration_files(game_dir, data) as cfg:
        if cfg.get("manual_blueprint_dir"):
            raise MigrationError("迁移后设置了手动蓝图目录，请先核对并清空该设置再撤销。")
        result = _restore_game_path(game_dir, data, ignore_running_game)
        manual = result["record"].get("old_manual_blueprint_dir") or ""
        if manual:
            cfg["manual_blueprint_dir"] = manual
        (data / UNDO_FILENAME).unlink()
        return result


def _restore_game_path(game_dir, data_dir, ignore_running_game: bool) -> dict:
    rec = load_undo_record(data_dir)
    if not rec:
        raise MigrationError("没有可以撤销的迁移记录。")
    if not ignore_running_game:
        _check_game_closed("游戏正在运行，先把游戏关了再撤销（不然游戏可能又把 path.txt 写回去）。")
    cur_raw = read_path_txt(game_dir, strict=True) or ""
    try:
        cur = Path(cur_raw.strip())
        new_root = Path(rec.get("new_docs_root") or "")
        same = cur.is_absolute() and new_root.is_absolute() and cur.resolve() == new_root.resolve()
    except OSError:
        same = False
    if not same:
        raise MigrationError("path.txt 现在指的不是上次迁移的新位置，没法自动撤销。")
    pf = path_txt_path(game_dir)
    if not rec.get("path_file") or pf.resolve() != Path(rec["path_file"]).resolve():
        raise MigrationError("游戏安装目录已变更，无法自动撤销。")
    old_root = Path(rec["old_docs_root"])
    old_data = old_root / GAME_DIR_NAME
    if (not old_root.is_absolute() or not old_data.is_dir() or is_link_or_junction(old_data)
            or is_link_or_junction(old_data / "Blueprint") or is_link_or_junction(old_data / "Save")
            or Path(rec["old_blueprint_dir"]).resolve() != (old_data / "Blueprint").resolve()):
        raise MigrationError(f"无法确认原游戏数据目录：{old_data}，未撤销。")
    manual = rec.get("old_manual_blueprint_dir")
    if manual and Path(manual).resolve() != (old_data / "Blueprint").resolve():
        raise MigrationError("原手动蓝图目录与存档位置不一致，未撤销。")
    if rec.get("files") and not _has_data_files(old_data):
        raise MigrationError(f"原游戏数据目录为空或无法读取：{old_data}，未撤销。")
    if rec.get("had_saves") and not _has_data_files(old_data / "Save"):
        raise MigrationError(f"找不到迁移前的存档：{old_data / 'Save'}，未撤销。")
    expected = rec.get("save_digests")
    if expected is not None and (not isinstance(expected, dict)
                                 or not expected.items() <= _save_digests(old_data).items()):
        raise MigrationError("原目录中有存档丢失或已更改，请先核对存档，未撤销。")
    original = rec.get("path_backup")
    if original:
        source = Path(original)
        if (not source.name.startswith(f"{pf.name}.bak-") or source.parent.resolve() != pf.parent.resolve()
                or is_link_or_junction(source)):
            raise MigrationError("无法确认原路径配置备份的位置，未撤销。")
        previous = source.read_bytes()
    elif rec.get("old_path_text"):
        previous = rec["old_path_text"].encode("utf-8")
    else:
        previous = None
    backup = backup_path_file(pf) or ""
    replace_file(pf, previous)
    if Path(resolve_blueprint_dir(game_dir, strict=True).data_root).resolve() != old_data.resolve():
        raise MigrationError("原配置未指向原数据目录，已取消撤销。")
    return {
        "from_docs_root": str(new_root),
        "restored_docs_root": str(old_root),
        "restored_blueprint_dir": rec.get("old_blueprint_dir") or "",
        "path_backup": backup,
        "record": rec,
    }


def reset_to_default_directory(
    game_dir: str | os.PathLike,
    *,
    documents_root: str | os.PathLike | None = None,
) -> dict:
    """把 path.txt 清空，回到默认的“文档”目录（不搬任何文件）。

    默认目录里如果没有 Save/Blueprint，游戏会当作全新环境，别乱用。
    返回清空前 path.txt 的旧内容。
    """
    old = read_path_txt(game_dir) or ""
    backup = backup_and_write_path_txt(game_dir, None)
    return {"old": old, "backup": backup or ""}
