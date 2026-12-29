"""游戏目录、Configs\\path.txt 与生效蓝图目录的查找。

游戏的数据根目录默认在 ``文档\\Dyson Sphere Program``；如果
``<游戏目录>\\Configs\\path.txt`` 里写了别的目录（比如 ``H:\\DSP BP``），
游戏会把整个数据根目录换成 ``<那个目录>\\Dyson Sphere Program``。
蓝图就在数据根目录下面的 ``Blueprint`` 里。

所以这个模块只认识 path.txt 和默认文档目录，不写死任何人的盘符。
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path


GAME_DIR_NAME = "Dyson Sphere Program"
GAME_EXE = "DSPGAME.exe"
STEAM_APPID = "1366540"


# --------------------------------------------------------------------------- #
# 文档目录（Windows 可能被 OneDrive 重定向，先从系统接口拿）
# --------------------------------------------------------------------------- #

def _windows_documents_dir() -> Path | None:
    """问 Windows 的“文档”到底在哪。拿不到返回 None。"""
    try:
        import ctypes
        from uuid import UUID

        # FOLDERID_Documents，遵守用户的文档目录重定向。
        folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
            UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7").bytes_le)
        out = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(out))
        if hr == 0 and out.value:
            value = Path(out.value)
            try:
                ctypes.windll.ole32.CoTaskMemFree(out)
            except Exception:
                pass
            return value
    except Exception:
        pass

    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(str(value)))
    except Exception:
        pass
    return None


def documents_dir() -> Path:
    """当前用户的“文档”目录。"""
    if sys.platform == "win32":
        found = _windows_documents_dir()
        if found is not None:
            return found
    return Path.home() / "Documents"


# --------------------------------------------------------------------------- #
# path.txt
# --------------------------------------------------------------------------- #

def _read_text(path: Path, *, strict: bool = False) -> str | None:
    """旧工具还可能写无 BOM 的 UTF-16。盘符和路径分隔符可用来区分字节序。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        if strict:
            raise
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif b"\x00" in raw[:2]:
        encodings = ("utf-16-be" if raw.startswith(b"\x00") else "utf-16-le",)
    else:
        encodings = ("utf-8-sig", "gbk")
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
            if "\x00" not in text:
                return text
        except (UnicodeDecodeError, LookupError):
            continue
    if strict:
        raise OSError(f"无法识别游戏路径配置的编码：{path}")
    return None


def read_path_txt(game_dir: str | os.PathLike, *, strict: bool = False) -> str | None:
    """读 Configs\\path.txt 的覆盖目录。没文件或空内容返回 None。"""
    path = Path(game_dir) / "Configs" / "path.txt"
    text = _read_text(path, strict=strict)
    if text is None:
        return None
    text = text.strip().strip("\ufeff").strip()
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        text = text[1:-1].strip()
    return text or None


def path_txt_path(game_dir: str | os.PathLike) -> Path:
    return Path(game_dir) / "Configs" / "path.txt"


def is_link_or_junction(path: Path) -> bool:
    """兼容没有 Path.is_junction() 的 Windows Python，保留普通云文件。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None))


# --------------------------------------------------------------------------- #
# 蓝图目录解析
# --------------------------------------------------------------------------- #

@dataclass
class BlueprintLocation:
    """一次解析的结果。所有路径都是绝对路径（尽量）。"""

    game_dir: str
    path_file: str
    docs_root: str          # 装 “Dyson Sphere Program” 的那层：H:\DSP BP
    data_root: str          # …\Dyson Sphere Program
    blueprint_dir: str      # …\Blueprint
    source: str             # path.txt | default | manual
    override_raw: str = ""  # path.txt 里原样写了什么
    exists: bool = False
    data_root_exists: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def resolve_blueprint_dir(
    game_dir: str | os.PathLike | None,
    *,
    documents_root: str | os.PathLike | None = None,
    manual_blueprint_dir: str | os.PathLike | None = None,
    strict: bool = False,
) -> BlueprintLocation:
    """按游戏自己的规则算出生效的蓝图目录。

    manual_blueprint_dir 是用户在软件里手动指定的（优先级最高）。
    """
    game = str(Path(game_dir)) if game_dir else ""
    if manual_blueprint_dir:
        bp = Path(manual_blueprint_dir)
        data_root = bp.parent
        docs_root = data_root.parent
        return BlueprintLocation(
            game_dir=game,
            path_file=str(path_txt_path(game)) if game else "",
            docs_root=str(docs_root),
            data_root=str(data_root),
            blueprint_dir=str(bp),
            source="manual",
            override_raw=(read_path_txt(game) or "") if game else "",
            exists=bp.is_dir(),
            data_root_exists=data_root.is_dir(),
        )

    override = read_path_txt(game, strict=strict) if game else None
    if override:
        docs_root = Path(override)
        if strict and not docs_root.is_absolute():
            raise OSError(f"游戏 path.txt 未指定本机可用的绝对路径：{override}")
        data_root = docs_root / GAME_DIR_NAME
        source = "path.txt"
        # 少数迁移工具会把 path.txt 直接写成数据目录本身（…\Dyson Sphere Program）
        if (not data_root.exists() and docs_root.name.lower() == GAME_DIR_NAME.lower()
                and (docs_root / "Blueprint").exists()):
            data_root = docs_root
            docs_root = data_root.parent
    else:
        docs = Path(documents_root) if documents_root else documents_dir()
        data_root = docs / GAME_DIR_NAME
        docs_root = docs
        source = "default"

    bp = data_root / "Blueprint"
    return BlueprintLocation(
        game_dir=game,
        path_file=str(path_txt_path(game)) if game else "",
        docs_root=str(docs_root),
        data_root=str(data_root),
        blueprint_dir=str(bp),
        source=source,
        override_raw=override or "",
        exists=bp.is_dir(),
        data_root_exists=data_root.is_dir(),
    )


def publish_new_file(temporary: Path, destination: Path) -> None:
    """同卷发布完整文件，拒绝覆盖同名文件。临时文件由调用方负责清理。"""
    if os.name == "nt":
        temporary.rename(destination)  # Windows 上同名文件会导致 rename 失败。
        return
    try:
        temporary.chmod(0o600)
        os.link(temporary, destination)
        return
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM, errno.EXDEV):
            raise
    # FAT/exFAT 等不支持硬链接。独占创建空文件占位，再将完整临时文件同卷改名。
    with destination.open("xb") as marker:
        reserved = os.fstat(marker.fileno())

    def still_reserved():
        try:
            current = destination.lstat()
        except FileNotFoundError:
            return False
        return current.st_size == 0 and os.path.samestat(reserved, current)

    if not still_reserved():
        raise FileExistsError(f"目标文件已发生变化：{destination}")
    try:
        temporary.replace(destination)
    except OSError:
        if still_reserved():
            destination.unlink()
        raise


def replace_file(path: Path, content: bytes | None, *, overwrite: bool = True) -> None:
    """使用同目录唯一临时文件写入。None 表示恢复到原本无文件的状态。"""
    if content is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(content)
        if overwrite:
            os.replace(tmp, path)
        else:
            publish_new_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def backup_path_file(p: Path) -> str | None:
    """把配置的原始字节保存在同一目录。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    backup: str | None = None
    if p.exists():
        stamp = __import__("time").strftime("%Y%m%d-%H%M%S")
        content = p.read_bytes()
        n = 0
        while True:
            b = p.with_name(f"{p.name}.bak-{stamp}" + (f"-{n}" if n else ""))
            try:
                replace_file(b, content, overwrite=False)
                backup = str(b)
                break
            except FileExistsError:
                n += 1
    return backup


def backup_and_write_path_txt(game_dir: str | os.PathLike, value: str | None) -> str | None:
    """备份旧 path.txt 后写新值，None 表示清空。"""
    p = path_txt_path(game_dir)
    backup = backup_path_file(p)
    replace_file(p, (value or "").encode("utf-8"))
    return backup


# --------------------------------------------------------------------------- #
# 找游戏目录（注册表 / 蓝图管理工具的配置 / Steam 库）
# --------------------------------------------------------------------------- #

def _candidate_game_dirs() -> list[Path]:
    out: list[Path] = []

    env_dir = os.environ.get("DSP_GAME_DIR")
    if env_dir:
        out.append(Path(env_dir))

    # 之前用过的蓝图目录管理工具（BluePrintManageConfig.json）记下的 GamePath
    for docs in (documents_dir(),):
        cfg = docs / GAME_DIR_NAME / "BluePrintManageConfig.json"
        try:
            data = json.loads(cfg.read_text(encoding="utf-8-sig"))
            gp = data.get("GamePath")
            if gp:
                out.append(Path(str(gp)))
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winreg

            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(
                        root,
                        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App {STEAM_APPID}",
                    ) as key:
                        loc, _ = winreg.QueryValueEx(key, "InstallLocation")
                        if loc:
                            out.append(Path(loc))
                except OSError:
                    pass

            steam = None
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    steam, _ = winreg.QueryValueEx(key, "SteamPath")
            except OSError:
                pass
            steam_roots = []
            if steam:
                steam_roots.append(Path(steam))
            for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                         os.environ.get("ProgramFiles", r"C:\Program Files")):
                steam_roots.append(Path(base) / "Steam")

            for sr in steam_roots:
                vdf = sr / "steamapps" / "libraryfolders.vdf"
                try:
                    text = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                        out.append(Path(m.group(1).replace("\\\\", "\\")) / "steamapps" / "common" / GAME_DIR_NAME)
                except OSError:
                    pass
                out.append(sr / "steamapps" / "common" / GAME_DIR_NAME)
        except Exception:
            pass

    # 常见盘符上的 SteamLibrary（只 stat，不递归）
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        out.append(Path(f"{letter}:\\SteamLibrary\\steamapps\\common\\{GAME_DIR_NAME}"))
        out.append(Path(f"{letter}:\\Steam\\steamapps\\common\\{GAME_DIR_NAME}"))

    # 去重、保序
    seen: set[str] = set()
    uniq: list[Path] = []
    for p in out:
        k = str(p).rstrip("\\/").lower()
        if k and k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def find_game_dir() -> Path | None:
    """找到戴森球计划的游戏目录。找不到返回 None。"""
    for p in _candidate_game_dirs():
        try:
            if (p / GAME_EXE).is_file() or (p / "DSPGAME_Data").is_dir():
                return p
        except OSError:
            continue
    return None


def is_game_running(*, strict: bool = False) -> bool:
    """只查询进程名。迁移时须区分未运行与查询失败。"""
    if sys.platform != "win32":
        return False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
            capture_output=True, text=True, errors="ignore", timeout=10, check=True,
            creationflags=flags,
        )
        return GAME_EXE.lower() in (out.stdout or "").lower()
    except (OSError, subprocess.SubprocessError) as exc:
        if strict:
            raise OSError(f"无法确认游戏是否已退出，请检查进程查询权限：{exc}") from exc
        return False
