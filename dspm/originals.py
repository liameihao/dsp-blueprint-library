"""上传、批量导入、付费下载、同步和备份共用的蓝图原件检查。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from dspbp.codec import BlueprintError, read_blueprint_bytes
from dspbp.md5f import md5f

from . import paths
from .bpcheck import DYSON_PREFIX, MAX_TEXT_BYTES, MECHA_MAGIC, PREFIX
from .kinds import KIND_EXT, upload_path


def validate_original(name: str, content: bytes, kind: str, size: int) -> None:
    if not 0 < len(content) <= MAX_TEXT_BYTES or (size and size != len(content)):
        raise OSError(f"蓝图原件大小异常：{name}")
    # 与库中已验证的上传指纹比对，无需解压蓝图内部的数据体。
    fingerprint = Path(name).stem.upper()
    if kind == "mecha":
        valid = (content.startswith((MECHA_MAGIC, b"\x12" + MECHA_MAGIC))
                 and hashlib.sha256(content).hexdigest().upper() == fingerprint)
    else:
        text = content.removeprefix(b"\xef\xbb\xbf").strip()
        prefix = DYSON_PREFIX if kind == "dyson_sphere" else PREFIX
        valid = (text.startswith(prefix.encode()) and text[-33:-32] == b'"'
                 and text[-32:].upper() == fingerprint.encode()
                 and md5f(text[:-33]).upper() == fingerprint)
    if not valid:
        raise OSError(f"蓝图原件与记录的指纹不符：{name}")


def _original_path(upload_dir: Path, fp: str, kind: str) -> Path:
    length = 64 if kind == "mecha" else 32
    if (not isinstance(kind, str) or kind not in KIND_EXT or not isinstance(fp, str)
            or len(fp) != length or not re.fullmatch("[0-9a-fA-F]+", fp)):
        raise OSError("原件的类型或指纹格式不正确。")
    src = upload_path(upload_dir, fp, kind)
    if (upload_dir.is_symlink() or src.is_symlink()
            or src.resolve() != upload_dir.parent.resolve() / upload_dir.name / src.name):
        raise OSError(f"原件指向其他位置：{src.name}")
    return src


def read_original(upload_dir: Path, bp: dict, *, verified_sha256: str | None = None) -> bytes:
    """只读已入库的原件。同步时可复用该指纹已验证过的内容摘要。"""
    kind = bp.get("kind") or "factory"
    src = _original_path(upload_dir, bp.get("fingerprint"), kind)
    if not src.exists():
        raise FileNotFoundError(f"原件缺失：{src.name}")
    if not src.is_file():
        raise OSError(f"原件不是普通文件：{src.name}")
    try:
        content = read_blueprint_bytes(src)
    except BlueprintError as exc:
        raise OSError(f"{src.name}：{exc}") from exc
    size = bp.get("size_bytes") or 0
    if verified_sha256 and hashlib.sha256(content).hexdigest() == verified_sha256:
        if 0 < len(content) <= MAX_TEXT_BYTES and size in (0, len(content)):
            return content
    validate_original(src.name, content, kind, size)
    return content


def ensure_original(upload_dir: Path, fp: str, kind: str, payload: bytes, previous=None) -> bool:
    """用已校验的原件补缺。返回是否新建文件，不覆盖现有内容或更改库内资料。"""
    if previous is not None and (previous["kind"] != kind
                                 or previous["size_bytes"] not in (0, len(payload))):
        raise OSError("已入库蓝图的类型或大小与原件不符，请核对。")
    target = _original_path(upload_dir, fp, kind)
    if not 0 < len(payload) <= MAX_TEXT_BYTES:
        raise OSError(f"蓝图原件大小异常：{target.name}")
    upload_dir.mkdir(parents=True, exist_ok=True)
    created = False
    if not target.exists():
        try:
            paths.replace_file(target, payload, overwrite=False)
            created = True
        except FileExistsError:
            pass  # 并发导入先写入了同名文件，仍须核对实际内容。
    if target.is_symlink() or not target.is_file():
        raise OSError(f"原件路径不是普通文件，未覆盖：{target.name}")
    with target.open("rb") as f:
        if f.read(len(payload) + 1) != payload:
            raise OSError(f"原件内容与导入文件不符，未覆盖：{target.name}")
    return created
