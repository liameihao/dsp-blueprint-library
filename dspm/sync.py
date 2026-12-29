"""订阅 → 本机蓝图文件夹的同步。

规矩：
  - 工厂 → ``<Blueprint>\\订阅\\``；戴森球 → ``<DysonBluePrint>\\订阅\\``；
    机甲 → ``<Customize>\\Mecha\\``（文件名带 [订阅] 前缀）；
  - 文件名 ``作者 - 名称 [指纹前8位]`` + 各自扩展名；
  - 先写临时文件，再独占发布，不覆盖已有文件；
  - 最后一个账号退订后，仅移除程序管理且内容未改动的文件；
  - 同步成功（新装或已存在）就给 usage 记一笔；一人一图只算一次。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import paths
from .config import load_local_config, save_local_config
from .kinds import KIND_EXT, upload_path
from .originals import read_original

_SYNC_LOCK = threading.Lock()

SYNC_DIR_NAME = "订阅"
STATE_FILE = "sync_state.json"
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
             *(prefix + n for prefix in ("COM", "LPT") for n in "123456789¹²³")}


@contextmanager
def local_file_lock(data_dir: Path):
    """同进程按顺序执行。另一进程正在同步或迁移时，拒绝并发写入。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    # 文件描述符关闭时自动释放锁。保留文件，避免并发进程锁到不同文件。
    with _SYNC_LOCK, (data_dir / ".sync.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError(f"无法锁定同步目录，请确认没有其他进程正在同步或迁移：{exc}") from exc
        yield


def safe_file_name(name: str, max_len: int = 90) -> str:
    s = _BAD_CHARS.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    if not s:
        s = "未命名蓝图"
    if s.partition(".")[0].rstrip().upper() in _RESERVED:
        s = "_" + s
    return s


def sync_filename(bp: dict) -> str:
    author = safe_file_name(bp.get("author_name") or "佚名", 30)
    title = safe_file_name(bp.get("title") or "未命名蓝图", 60)
    fp = _BAD_CHARS.sub("_", (bp.get("fingerprint") or "")[:8].upper())
    kind = bp.get("kind") or "factory"
    ext = KIND_EXT.get(kind, ".txt")
    prefix = "[订阅] " if kind == "mecha" else ""
    suffix = f" [{fp}]{ext}"
    # 文件系统可能按 UTF-8 字节限制单个文件名，截断时保留指纹和扩展名。
    budget = 255 - len((prefix + suffix).encode("utf-8"))
    label = safe_file_name(f"{author} - {title}", 110)
    return prefix + label.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip(" .") + suffix


def target_path(bp: dict, blueprint_dir: str | os.PathLike) -> Path:
    """算这张图该落到本机哪里。

    工厂 → Blueprint\\订阅；戴森球 → DysonBluePrint\\订阅（辅助 MOD 会扫子目录，
    原版就复制蓝图码）；机甲 → Customize\\Mecha（原版就直接读这个目录）。
    """
    root = Path(blueprint_dir)
    kind = bp.get("kind") or "factory"
    if kind == "mecha":
        return root.parent / "Customize" / "Mecha" / sync_filename(bp)
    if kind == "dyson_sphere":
        return root.parent / "DysonBluePrint" / SYNC_DIR_NAME / sync_filename(bp)
    return root / SYNC_DIR_NAME / sync_filename(bp)


def _managed_target(target: Path, bp: dict, root: Path) -> bool:
    """状态记录仅用于复用旧文件名，不能改变写入或清理范围。"""
    expected = target_path(bp, root)
    anchor = root.parent if bp.get("kind") in ("dyson_sphere", "mecha") else root
    directory = anchor.resolve() / expected.parent.relative_to(anchor)
    return (not target.is_symlink() and target.parent.resolve() == directory
            and target.suffix == expected.suffix
            and target.stem.endswith(f"[{bp['fingerprint'][:8].upper()}]")
            and (bp.get("kind") != "mecha" or target.name.startswith("[订阅] ")))


def _state_path(data_dir: Path) -> Path:
    return data_dir / STATE_FILE


def _load_states(data_dir: Path, *, strict: bool = False) -> dict:
    try:
        data = json.loads(_state_path(data_dir).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("states"), dict):
            raise ValueError("同步记录格式不正确。")
        for key, state in data["states"].items():
            if not isinstance(state, dict) or not isinstance(state.get("items"), dict):
                raise ValueError("同步记录中的文件列表格式不正确。")
            uid = state.get("user_id")
            if "::u" in key and (type(uid) is not int or uid < 1 or not key.endswith(f"::u{uid}")):
                raise ValueError("同步记录与账号不匹配。")
            for bid, item in state["items"].items():
                if (not bid.isdecimal() or not isinstance(item, dict)
                        or any(not isinstance(item.get(k, ""), str) or "\x00" in item.get(k, "")
                               for k in ("target", "filename", "fingerprint", "kind", "sha256"))):
                    raise ValueError("同步记录中的文件信息格式不正确。")
        return data["states"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        if strict:
            raise OSError(f"无法读取同步记录：{exc}") from exc
        return {}


def _save_states(data_dir: Path, states: dict) -> None:
    p = _state_path(data_dir)
    payload = json.dumps({"states": states}, ensure_ascii=False, indent=1)
    paths.replace_file(p, payload.encode("utf-8"))


def _key(blueprint_dir: Path | str, user_id: int | None = None) -> str:
    """一个蓝图目录 + 一个用户一份状态。同机多账号别互相冲掉。"""
    k = str(blueprint_dir).lower()
    if user_id is not None:
        k += f"::u{user_id}"
    return k


def _managed_digest(item: dict, resolved: Path) -> str | None:
    """仅承认安装时的实际路径。目录链接改指别处后，同名同内容也不能认领。"""
    if item.get("managed") is True and Path(item.get("target", "")) == resolved:
        return item.get("sha256")
    return None


def _verified_digest(item: dict) -> str | None:
    """旧版本只记录当时的内容摘要，不能证明已核对入库指纹。"""
    return item.get("sha256") if item.get("fingerprint_verified") is True else None


def copy_migrated_states(data_dir: Path, old: Path, new: Path) -> None:
    """在迁移锁内为每个账号复制记录。保留原目录的记录，便于撤销。"""
    states = _load_states(data_dir, strict=True)
    # 目标数据目录迁移前为空。曾在这里使用过的记录不再有效。
    updated = {k: v for k, v in states.items() if not k.startswith(_key(new) + "::u")}
    for key, state in states.items():
        uid = state.get("user_id")
        if uid is None or key != _key(old, uid):
            continue
        items = {}
        for bid, item in state.get("items", {}).items():
            source = Path(item["target"]) if item.get("target") else old / item.get("filename", "")
            if not item.get("fingerprint") or not _managed_target(source, item, old) or not source.is_file():
                continue
            target = target_path(item, new).with_name(source.name)
            if not _managed_target(target, item, new):
                raise OSError(f"迁移后的订阅路径异常：{target}")
            content = source.read_bytes()
            if target.read_bytes() != content:
                raise OSError(f"迁移后的订阅文件与原文件不一致：{target}")
            # 用户自行放入或编辑过的文件，即使成功复制也不能由退订操作删除。
            managed = hashlib.sha256(content).hexdigest() == _managed_digest(item, source.resolve())
            items[bid] = {**item, "target": str(target.resolve()), "managed": managed}
        # 旧报告中的路径和问题属于原目录，新位置首次同步后再展示。
        updated[_key(new, uid)] = {"user_id": uid, "items": items}
    if updated != states:
        _save_states(data_dir, updated)


def update_local_settings(data_dir, **changes) -> dict:
    """局部更新本机设置，避免与迁移同时写入时覆盖新的目录配置。"""
    with local_file_lock(Path(data_dir)):
        cfg = load_local_config(data_dir, strict=True)
        cfg.update(changes)
        save_local_config(data_dir, cfg)
        return cfg


def get_locations(data_dir: str | os.PathLike, *, strict: bool = False) -> dict:
    """当前本机设置下的游戏目录 + 生效蓝图目录。"""
    d = Path(data_dir)
    try:
        cfg = load_local_config(d, strict=strict)
    except ValueError as exc:
        raise OSError(f"本机设置格式不正确，未同步：{exc}") from exc
    game = cfg.get("game_dir") or ""
    if game:
        found = Path(game)
    else:
        found = paths.find_game_dir()
    manual = cfg.get("manual_blueprint_dir") or None
    if strict and game and not manual and (not found.is_absolute() or not found.is_dir()):
        raise OSError(f"无法找到已设置的游戏目录：{game}")
    if strict and manual and not Path(manual).is_absolute():
        raise OSError(f"手动蓝图目录不是本机可用的绝对路径：{manual}")
    loc = paths.resolve_blueprint_dir(
        found if found else None, manual_blueprint_dir=manual, strict=strict)
    out = loc.to_dict()
    out["game_detected"] = str(found) if found else ""
    out["manual_blueprint_dir"] = manual or ""
    out["configured_game_dir"] = game
    return out


def sync_subscriptions(
    store,
    user_id: int,
    *,
    data_dir: str | os.PathLike,
    blueprint_dir: str | os.PathLike | None = None,
) -> dict:
    """把一个用户的订阅同步进本机蓝图目录。返回一份报告。"""
    # 桌面请求与自动同步可能同时触发，状态快照与文件操作必须串行。
    with local_file_lock(Path(data_dir)):
        return _sync(store, user_id, Path(data_dir), blueprint_dir)


def _sync(store, user_id: int, d: Path, blueprint_dir) -> dict:
    uploads = d / "uploads"
    if blueprint_dir is None:
        loc = get_locations(d, strict=True)
        blueprint_dir = loc["blueprint_dir"]
    bpdir = Path(blueprint_dir)
    subs = store.list_subscribed(user_id)

    states = _load_states(d, strict=True)
    key = _key(bpdir, user_id)
    old_state = states.get(key) or {"items": {}}
    old_items: dict = old_state.get("items") or {}
    new_items = old_items.copy()
    # 跨账号按实际路径共享。来源不明或不同账号的记录有冲突时保留文件。
    shared: dict[Path, str | None] = {}
    for other_key, state in states.items():
        if other_key == key:
            continue
        for item in state.get("items", {}).values():
            if item.get("target"):
                path = Path(item["target"]).resolve()
            elif item.get("filename") and other_key.startswith(_key(bpdir) + "::u"):
                path = (bpdir / item["filename"]).resolve()
            else:
                continue
            digest = _managed_digest(item, path)
            shared[path] = digest if shared.get(path, digest) == digest else None
    report = {
        "blueprint_dir": str(bpdir),
        "total": len(subs),
        "installed": [],
        "unchanged": 0,
        "missing_source": [],
        "errors": [],
        "removed": [],
        "preserved": [],
        "usage_recorded": 0,
        "at": int(time.time()),
    }
    subscribed_ids: list[int] = []

    if subs:
        bpdir.mkdir(parents=True, exist_ok=True)
        subdir = bpdir / SYNC_DIR_NAME
        subdir.mkdir(parents=True, exist_ok=True)

    for bp in subs:
        bpid = int(bp["id"])
        fp = bp.get("fingerprint") or ""
        kind = bp.get("kind") or "factory"
        old = old_items.get(str(bpid)) or {}
        target = None
        if old.get("fingerprint") == fp:
            if old.get("target"):
                target = Path(old["target"])
            elif old.get("filename"):  # 旧版状态：相对 Blueprint 的路径
                target = bpdir / old["filename"]
        try:
            verified = _verified_digest(old) if target is not None and old.get("kind") == kind else None
            try:
                src_bytes = read_original(uploads, bp, verified_sha256=verified)
            except FileNotFoundError:
                report["missing_source"].append({"id": bpid, "title": bp.get("title", "")})
                continue
            digest = hashlib.sha256(src_bytes).hexdigest()
            # 手动选定的目录链接可能换了位置。此时重新按当前目录同步。
            tracked = target is not None and _managed_target(target, bp, bpdir)
            if not tracked:
                target = target_path(bp, bpdir)
                if not _managed_target(target, bp, bpdir):
                    raise OSError("订阅路径异常，已跳过写入。")
            if target.is_file():
                if target.read_bytes() != src_bytes:
                    report["preserved"].append({"id": bpid, "path": str(target),
                                                "reason": "本地文件有改动，已保留。"})
                    continue
                resolved = target.resolve()
                managed = tracked and _managed_digest(old, resolved) == digest
                if resolved in shared:
                    managed = (managed or not tracked) and shared[resolved] == digest
                report["unchanged"] += 1
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                paths.replace_file(target, src_bytes, overwrite=False)
                resolved = target.resolve()
                managed = True
                report["installed"].append({"id": bpid, "title": bp.get("title", ""),
                                            "path": str(target)})
            new_items[str(bpid)] = {
                "target": str(resolved),
                "managed": managed,
                "sha256": digest,
                "fingerprint_verified": True,
                "fingerprint": fp,
                "title": bp.get("title", ""),
                "kind": kind,
                "synced_at": int(time.time()),
            }
            subscribed_ids.append(bpid)
        except OSError as exc:
            report["errors"].append({"id": bpid, "error": str(exc)})

    # 已下架、缺少原件或本次读写失败都不算退订。
    active = {str(bp["id"]) for bp in subs}
    for bid, old in old_items.items():
        if bid in active or store.is_subscribed(user_id, int(bid)):
            continue
        new_items.pop(bid)
        if not old.get("target"):
            continue
        p = Path(old["target"])
        try:
            if not p.is_file():
                continue
            item = {"id": int(bid), "title": old.get("title", ""), "path": str(p)}
            resolved = p.resolve()
            digest = _managed_digest(old, resolved)
            if not digest:
                report["preserved"].append({**item, "reason": "已有文件或来源不明，已保留。"})
                continue
            if resolved in shared:
                report["preserved"].append({**item, "reason": "其他账号仍在使用该文件。"})
                continue
            if not old.get("fingerprint") or not _managed_target(p, old, bpdir):
                report["preserved"].append({**item, "reason": "无法确认订阅路径，已保留文件。"})
                continue
            # 核对原件可能耗时，完成后再检查订阅和本地内容。
            fp, kind = old["fingerprint"], old.get("kind") or "factory"
            try:
                original = read_original(uploads, old, verified_sha256=_verified_digest(old))
            except OSError:
                original = None
            original_ok = (original is not None and upload_path(uploads, fp, kind).resolve() != resolved
                           and hashlib.sha256(original).hexdigest() == digest)
            before = p.stat()
            if p.resolve() != resolved or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                report["preserved"].append({**item, "reason": "本地文件有改动，已保留。"})
                continue
            # 只在最后复核和移除文件时阻止新订阅，避免在数据库锁内读取整份文件。
            with store.conn() as db:
                db.execute("BEGIN IMMEDIATE")
                owner = db.execute("SELECT user_id FROM subscriptions WHERE blueprint_id=? LIMIT 1",
                                   (int(bid),)).fetchone()
                if owner:
                    # 另一账号可能首次同步失败，尚无文件记录。让其接管已核实的受管副本。
                    uid = owner[0]
                    if uid == user_id:
                        new_items[bid] = old
                    else:
                        state = states.setdefault(_key(bpdir, uid), {"user_id": uid, "items": {}})
                        state["items"].setdefault(bid, old)
                    report["preserved"].append({**item, "reason": "仍有账号订阅，已保留文件。"})
                    continue
                if not original_ok:
                    report["preserved"].append({**item, "reason": "库中原件缺失或不一致，已保留本机副本。"})
                    continue
                current = p.lstat()
                if (not os.path.samestat(before, current) or before.st_size != current.st_size
                        or before.st_mtime_ns != current.st_mtime_ns):
                    report["preserved"].append({**item, "reason": "本地文件有改动，已保留。"})
                else:
                    p.unlink()
                    report["removed"].append(item)
        except (OSError, sqlite3.Error) as exc:
            new_items[bid] = old
            report["errors"].append({"id": int(bid), "error": f"删除本地文件失败：{exc}"})

    if subscribed_ids:
        try:
            report["usage_recorded"] = store.record_usage(user_id, subscribed_ids)
        except sqlite3.Error as exc:
            report["errors"].append({"id": 0, "error": f"使用记录写入失败：{exc}"})
    states[key] = {"user_id": user_id, "items": new_items, "updated_at": int(time.time()),
                   "last_sync": report}
    try:
        _save_states(d, states)
    except OSError as exc:
        report["errors"].append({"id": 0, "error": f"状态文件写不了：{exc}"})
    return report


def sync_status(data_dir: str | os.PathLike, user_id: int | None = None) -> dict:
    """读 state：上次同步了什么、什么时候。"""
    d = Path(data_dir)
    states = _load_states(d)
    loc = get_locations(d)
    if user_id is None:
        return {"location": loc, "last_sync_at": None, "items": []}
    key = _key(Path(loc["blueprint_dir"]), user_id)
    st = states.get(key) or {}
    return {
        "location": loc,
        "last_sync_at": st.get("updated_at"),
        "last_sync": st.get("last_sync"),
        "items": list((st.get("items") or {}).values()),
    }
