"""运行时目录与本地设置（data_dir/local.json）。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .paths import replace_file

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_PORT = 8765
LOCAL_CONFIG_FILE = "local.json"


def _default_data_dir() -> Path:
    """源码运行：项目下 data；打包成 exe：exe 旁边的 data（绿色便携）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return DEFAULT_DATA_DIR


def get_data_dir(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("DSPM_DATA")
    if env:
        return Path(env).expanduser().resolve()
    return _default_data_dir()


def _validate_local_config(data: dict, *, absolute: bool = False) -> None:
    if not isinstance(data, dict):
        raise ValueError("本机设置格式不正确。")
    for key in ("game_dir", "manual_blueprint_dir"):
        value = data.get(key)
        if value is not None and (not isinstance(value, str) or "\x00" in value):
            raise ValueError(f"本机设置中的 {key} 路径格式不正确。")
        if absolute and value and not Path(value).is_absolute():
            raise ValueError(f"本机设置中的 {key} 需要绝对路径。")


def load_local_config(data_dir: str | os.PathLike, *, strict: bool = False) -> dict:
    p = Path(data_dir) / LOCAL_CONFIG_FILE
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        _validate_local_config(data)
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}


def save_local_config(data_dir: str | os.PathLike, cfg: dict) -> None:
    _validate_local_config(cfg, absolute=True)
    p = Path(data_dir) / LOCAL_CONFIG_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    replace_file(p, json.dumps(cfg, ensure_ascii=False, indent=1).encode("utf-8"))
