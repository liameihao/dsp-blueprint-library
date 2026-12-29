"""命令行入口：python -m dspbp.cli <命令> ..."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from dspm.paths import replace_file

from .codec import Blueprint, BlueprintError, read_blueprint_bytes


def cmd_info(args: argparse.Namespace) -> int:
    bp = Blueprint.read_file(args.path, verify=not args.no_verify)
    info = bp.summary()
    info["校验"] = "通过" if not args.no_verify else "跳过"
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if args.list:
        for b in bp.buildings[: args.list]:
            print(f"  #{b.index:4d} item={b.item_id:5d} model={b.model_index:4d} "
                  f"({b.x:8.3f},{b.y:8.3f},{b.z:7.3f}) yaw={b.yaw:6.2f} "
                  f"out={b.output_object_index} in={b.input_object_index} "
                  f"recipe={b.recipe_id} filter={b.filter_id} params={b.parameters}")
    return 0


def cmd_roundtrip(args: argparse.Namespace) -> int:
    source = read_blueprint_bytes(args.path).decode("utf-8")
    bp, original = Blueprint.parse_with_data(source)
    again, rendered = Blueprint.parse_with_data(bp.serialize())
    same_header = again.raw_header_fields == bp.raw_header_fields
    same_data = rendered == original
    print(f"建筑数 {len(bp.buildings)} | 头部一致: {same_header} | 数据体一致: {same_data}")
    return 0 if same_header and same_data else 1


def cmd_shift(args: argparse.Namespace) -> int:
    if not all(map(math.isfinite, (args.dx, args.dy, args.dz))):
        raise BlueprintError("平移量必须是有限数值。")
    bp = Blueprint.read_file(args.path)
    for b in bp.buildings:
        b.shift(args.dx, args.dy, args.dz)
    source = Path(args.path)
    out = Path(args.out) if args.out else source.with_name(f"{source.stem}_shifted.txt")
    text = bp.serialize()
    try:
        replace_file(out, text.encode("utf-8"), overwrite=False)
    except FileExistsError:
        print(f"目标已存在：{out}。请用 --out 指定新的文件名。", file=sys.stderr)
        return 1
    print(f"已平移 {len(bp.buildings)} 个建筑 -> {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dspbp", description="戴森球计划蓝图工具")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("info", help="打印蓝图结构摘要")
    a.add_argument("path")
    a.add_argument("--list", type=int, default=0, help="额外列出前 N 个建筑")
    a.add_argument("--no-verify", action="store_true")
    a.set_defaults(func=cmd_info)

    a = sub.add_parser("roundtrip", help="解析再序列化，检查头部与解压后数据体是否一致")
    a.add_argument("path")
    a.set_defaults(func=cmd_roundtrip)

    a = sub.add_parser("shift", help="整体平移")
    a.add_argument("path")
    a.add_argument("--dx", type=float, default=0.0)
    a.add_argument("--dy", type=float, default=0.0)
    a.add_argument("--dz", type=float, default=0.0)
    a.add_argument("--out", help="输出到新文件，默认在源文件同目录生成 <文件名>_shifted.txt")
    a.set_defaults(func=cmd_shift)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, BlueprintError, UnicodeDecodeError, OverflowError) as exc:
        print(f"蓝图处理失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
