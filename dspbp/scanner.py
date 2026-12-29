"""扫描蓝图目录，生成索引。

只解析外层头部，不解压数据体。默认核对指纹，打包时可推迟到复制前核对。
指纹用 MD5F 算整段内容（不含尾部校验），同一张图改名重传指纹不变。
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

if not __package__:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dspbp.codec import PREFIX, read_blueprint_bytes
from dspbp.md5f import md5f
from dspm.paths import replace_file


@dataclass
class Entry:
    path: str
    rel_path: str
    file_name: str
    folder: str
    size: int
    header_version: str = ""
    layout: int = 0
    icons: list[int] = field(default_factory=list)
    game_version: str = ""
    name: str = ""
    long_desc: str = ""
    author: str = ""
    custom_version: str = ""
    timestamp_ticks: int = 0
    fingerprint: str = ""
    error: str = ""

    @property
    def author_guess(self) -> str:
        """从文件名和路径里猜作者，猜不出就是佚名。"""
        for sep in ("—", "——", "【", "】", "-", "_"):
            pass
        name = self.file_name
        for marker in ("——", "—", "【", "】"):
            if marker in name:
                head = name.split(marker)[0].strip()
                if 0 < len(head) <= 8:
                    return ""
        return ""


def scan_one(path: str, root: str, need_hash: bool = True) -> Entry | None:
    try:
        payload = read_blueprint_bytes(path)
        size = len(payload)
        text = payload.decode("utf-8-sig")
    except (OSError, ValueError):
        return None
    if not text.startswith(PREFIX):
        return None
    text = text.strip()
    try:
        first = text.index('"', len(PREFIX))
        last = len(text) - 33
        if last <= first or text[last] != '"':
            return None
        fingerprint = text[last + 1:].upper()
        if not re.fullmatch("[0-9A-F]{32}", fingerprint):
            return None
        if need_hash and md5f(text[:last].encode("utf-8")).upper() != fingerprint:
            return None
        parts = text[len(PREFIX):first].split(",", 15)
        if len(parts) < 11:
            return None
        entry = Entry(
            path=path,
            rel_path=os.path.relpath(path, root),
            file_name=os.path.basename(path),
            folder=os.path.dirname(os.path.relpath(path, root)),
            size=size,
            header_version=parts[0],
            layout=int(parts[1]),
            icons=[int(v) for v in parts[2:7]],
            timestamp_ticks=int(parts[8]),
            game_version=parts[9],
            name=urllib.parse.unquote(parts[10]),
        )
        # 头部版本 0：短名之后只剩一个长描述；版本 1 起多了作者、自定义版本、外部字段、描述
        if parts[0] == "0":
            entry.long_desc = urllib.parse.unquote(parts[11]) if len(parts) > 11 else ""
        else:
            entry.author = urllib.parse.unquote(parts[11]).strip() if len(parts) > 11 else ""
            entry.custom_version = urllib.parse.unquote(parts[12]).strip() if len(parts) > 12 else ""
            entry.long_desc = urllib.parse.unquote(parts[14]) if len(parts) > 14 else ""
        # 尾部的校验值就是内容指纹：同样内容算出来一定一样，改一个字就变
        entry.fingerprint = fingerprint
        return entry
    except (ValueError, IndexError):
        return None


def scan(root: str, need_hash: bool = True) -> list[Entry]:
    if not os.path.isdir(root):
        raise FileNotFoundError(f"蓝图目录不存在或不可用：{root}")
    out: list[Entry] = []
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.lower().endswith(".txt"):
                continue
            e = scan_one(os.path.join(dirpath, fn), root, need_hash)
            if e:
                out.append(e)
    return out


def main(argv: list[str]) -> int:
    root = argv[1] if len(argv) > 1 else r"H:\DSP BP\Dyson Sphere Program\Blueprint"
    dst = argv[2] if len(argv) > 2 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "index.json")
    try:
        entries = scan(root)
        target = Path(dst)
        if target.exists() and any(target.samefile(entry.path) for entry in entries):
            raise ValueError("索引文件不能覆盖蓝图原件。")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "root": root,
            "count": len(entries),
            "items": [asdict(e) for e in entries],
        }
        replace_file(target, json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"生成索引失败：{exc}", file=sys.stderr)
        return 1
    print(f"扫描 {len(entries)} 张蓝图 -> {dst}")

    import collections
    by_folder = collections.Counter(e.folder.split(os.sep)[0] for e in entries)
    by_ver = collections.Counter(e.game_version for e in entries)
    print("\n顶层目录分布 top10:")
    for k, v in by_folder.most_common(10):
        print(f"  {k or '(根目录)':40s} {v}")
    print("\n游戏版本分布 top6:")
    for k, v in by_ver.most_common(6):
        print(f"  {k:20s} {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
