"""戴森球计划蓝图文件（BLUEPRINT:...）的解析与序列化。

外层格式：
    BLUEPRINT:<字段...>,<长描述>"<base64(gzip(数据体))>"<MD5F 校验>
数据体（version 1）：
    header(29) + areas(14 * n) + 建筑数(4) + buildings(61 * n + 4 * 参数数)

坐标单位是格，允许亚格偏移；yaw 单位是度。
"""

from __future__ import annotations

import base64
import binascii
import datetime
import gzip
import io
import math
import struct
import tempfile
import urllib.parse
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .md5f import md5f

PREFIX = "BLUEPRINT:"
MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_DATA_BYTES = 64 * 1024 * 1024
_EPOCH = datetime.datetime(1, 1, 1)

_HDR = struct.Struct("<LLLLLLLB")
_AREA = struct.Struct("<bbHHHHHH")
_BLD = struct.Struct("<LbffffffffHHLLbbbbbbHHH")

NO_LINK = 0xFFFFFFFF


class BlueprintError(ValueError):
    """蓝图内容不合法。"""


class UnsupportedDataVersion(BlueprintError):
    """保留已读出的版本，供只需展示元数据的调用者使用。"""

    def __init__(self, version: int):
        super().__init__(f"数据体版本 {version} 还不支持编辑。")
        self.version = version


def _read_limited(stream, limit: int, label: str) -> bytes:
    """分块读到上限后再试一个字节，避免为很小的蓝图也预分配整个上限。"""
    buffer = io.BytesIO()
    while chunk := stream.read(min(64 * 1024, limit - buffer.tell() + 1)):
        if buffer.tell() + len(chunk) > limit:
            raise BlueprintError(f"{label}超出大小上限（{limit / 1024**2:g} MiB）。")
        buffer.write(chunk)
    return buffer.getvalue()


def read_blueprint_bytes(path: str | Path) -> bytes:
    with open(path, "rb") as src:
        return _read_limited(src, MAX_TEXT_BYTES, "蓝图文件")


def normalize_text(text: str) -> str:
    if not isinstance(text, str):
        raise BlueprintError("蓝图得是文本。")
    try:
        if len(text) > MAX_TEXT_BYTES or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise BlueprintError(f"蓝图文本超出大小上限（{MAX_TEXT_BYTES / 1024**2:g} MiB）。")
    except UnicodeEncodeError as exc:
        raise BlueprintError("蓝图文本中存在无效字符。") from exc
    return text.strip().lstrip("\ufeff").strip()


def decode_payload(encoded: str) -> bytes:
    """工厂和戴森球共用的 Base64 + gzip 数据段；允许文本换行。"""
    try:
        encoded_bytes = encoded.encode("ascii").translate(None, b" \r\n\t")
        compressed = base64.b64decode(encoded_bytes, validate=True)
        with gzip.GzipFile(fileobj=io.BytesIO(compressed), mode="rb") as src:
            data = _read_limited(src, MAX_DATA_BYTES, "蓝图解压数据")
    except (UnicodeEncodeError, binascii.Error, OSError, EOFError, zlib.error) as exc:
        raise BlueprintError("蓝图数据段不是完整的 Base64 / gzip 数据。") from exc
    if not data:
        raise BlueprintError("蓝图数据段为空。")
    return data


@dataclass
class Area:
    index: int = 0
    parent_index: int = -1
    tropic_anchor: int = 0
    area_segments: int = 200
    anchor_x: int = 0
    anchor_y: int = 0
    width: int = 1
    height: int = 1


@dataclass
class Building:
    index: int = 0
    area_index: int = 0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    x2: float | None = None
    y2: float | None = None
    z2: float | None = None
    yaw: float = 0.0
    yaw2: float = 0.0
    item_id: int = 0
    model_index: int = 0
    output_object_index: int = NO_LINK
    input_object_index: int = NO_LINK
    output_to_slot: int = 0
    input_from_slot: int = 0
    output_from_slot: int = 0
    input_to_slot: int = 0
    output_offset: int = 0
    input_offset: int = 0
    recipe_id: int = 0
    filter_id: int = 0
    parameters: list[int] = field(default_factory=list)

    def _anchor2(self) -> tuple[float, float, float]:
        return (
            self.x if self.x2 is None else self.x2,
            self.y if self.y2 is None else self.y2,
            self.z if self.z2 is None else self.z2,
        )

    def shift(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> None:
        self.x2, self.y2, self.z2 = self._anchor2()
        self.x += dx
        self.y += dy
        self.z += dz
        self.x2 += dx
        self.y2 += dy
        self.z2 += dz


@dataclass
class Blueprint:
    layout: int = 22
    icons: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    timestamp: datetime.datetime = field(default_factory=datetime.datetime.now)
    game_version: str = "0.10.28.21014"
    short_desc: str = ""
    long_desc: str = ""
    data_version: int = 1
    cursor_x: int = 0
    cursor_y: int = 0
    cursor_target_area: int = 0
    dragbox_x: int = 1
    dragbox_y: int = 1
    primary_area_index: int = 0
    areas: list[Area] = field(default_factory=list)
    buildings: list[Building] = field(default_factory=list)
    raw_header_version: str = "0"
    raw_header_fields: tuple[str, ...] = field(default=(), repr=False, compare=False)
    raw_data_tail: bytes = field(default=b"", repr=False)

    # ---------- 解析 ----------

    @classmethod
    def parse(cls, text: str, verify: bool = True) -> "Blueprint":
        bp, _ = cls.parse_with_data(text, verify)
        return bp

    @classmethod
    def parse_with_data(cls, text: str, verify: bool = True) -> tuple["Blueprint", bytes]:
        """同时返回原始解压数据，便于独立核对解析和序列化结果。"""
        text = normalize_text(text)
        if not text.startswith(PREFIX):
            raise BlueprintError("不是蓝图文件（缺少 BLUEPRINT: 前缀）")

        first = text.find('"', len(PREFIX))
        if first < 0:
            raise BlueprintError("找不到蓝图数据段。")
        last = len(text) - 33
        if last <= first or text[last] != '"':
            raise BlueprintError("找不到尾部校验段")
        if verify:
            expect = md5f(text[:last].encode("utf-8"))
            if text[last + 1:].upper() != expect.upper():
                raise BlueprintError("校验不匹配，文件被改动过或不是游戏原格式")

        # 已知字段到第 15 个为止，其余扩展保留原文，写回时仍按原顺序拼接。
        parts = text[len(PREFIX):first].split(",", 15)
        if len(parts) < 11:
            raise BlueprintError(f"头部字段不足：{len(parts)}")

        raw_ver = parts[0]
        try:
            layout = int(parts[1])
            icons = [int(v) for v in parts[2:7]]
            timestamp = _EPOCH + datetime.timedelta(microseconds=int(parts[8]) // 10)
        except (ValueError, OverflowError) as exc:
            raise BlueprintError("蓝图头部的布局、图标或时间字段不正确。") from exc
        game_version = parts[9]
        short_desc = urllib.parse.unquote(parts[10])
        if raw_ver == "0":
            long_desc = urllib.parse.unquote(parts[11]) if len(parts) > 11 else ""
        else:
            # 新头部多了 作者、自定义版本、外部字段、描述
            long_desc = urllib.parse.unquote(parts[14]) if len(parts) > 14 else ""

        data = decode_payload(text[first + 1:last])

        pos = 0
        if len(data) < _HDR.size:
            raise BlueprintError("蓝图数据头不完整。")
        (version, cx, cy, cta, dbx, dby, pa, area_count) = _HDR.unpack_from(data, pos)
        pos += _HDR.size
        if version >= 2:
            raise UnsupportedDataVersion(version)

        if pos + area_count * _AREA.size + 4 > len(data):
            raise BlueprintError("蓝图区域或建筑数量字段不完整。")
        areas = []
        for _ in range(area_count):
            idx, parent, anchor, segs, ax, ay, w, h = _AREA.unpack_from(data, pos)
            pos += _AREA.size
            areas.append(Area(idx, parent, anchor, segs, ax, ay, w, h))

        (count,) = struct.unpack_from("<L", data, pos)
        pos += 4
        if count * _BLD.size > len(data) - pos:
            raise BlueprintError("建筑数量与数据长度不符。")

        buildings = []
        # 建筑及整数参数解码为 Python 对象后占用明显增加。只对需展开的记录
        # 采用原件的大小预算，未解析的扩展尾段仍可使用完整解压预算。
        record_bytes = count * _BLD.size
        for _ in range(count):
            if pos + _BLD.size > len(data):
                raise BlueprintError("建筑记录不完整。")
            (index, area_index, x, y, z, x2, y2, z2, yaw, yaw2,
             item_id, model_index, out_idx, in_idx,
             out_to_slot, in_from_slot, out_from_slot, in_to_slot,
             out_offset, in_offset, recipe_id, filter_id, param_count) = _BLD.unpack_from(data, pos)
            pos += _BLD.size
            if not all(map(math.isfinite, (x, y, z, x2, y2, z2, yaw, yaw2))):
                raise BlueprintError("建筑坐标或角度不是有限数值。")
            record_bytes += param_count * 4
            if record_bytes > MAX_TEXT_BYTES:
                raise BlueprintError(f"建筑和参数记录超出展开上限（{MAX_TEXT_BYTES / 1024**2:g} MiB）。")
            if pos + param_count * 4 > len(data):
                raise BlueprintError("建筑参数不完整。")
            params = list(struct.unpack_from(f"<{param_count}L", data, pos)) if param_count else []
            pos += 4 * param_count
            buildings.append(Building(
                index=index, area_index=area_index,
                x=x, y=y, z=z, x2=x2, y2=y2, z2=z2, yaw=yaw, yaw2=yaw2,
                item_id=item_id, model_index=model_index,
                output_object_index=out_idx, input_object_index=in_idx,
                output_to_slot=out_to_slot, input_from_slot=in_from_slot,
                output_from_slot=out_from_slot, input_to_slot=in_to_slot,
                output_offset=out_offset, input_offset=in_offset,
                recipe_id=recipe_id, filter_id=filter_id, parameters=params,
            ))

        return cls(
            layout=layout, icons=icons, timestamp=timestamp,
            game_version=game_version, short_desc=short_desc, long_desc=long_desc,
            data_version=version, cursor_x=cx, cursor_y=cy, cursor_target_area=cta,
            dragbox_x=dbx, dragbox_y=dby, primary_area_index=pa,
            areas=areas, buildings=buildings, raw_header_version=raw_ver,
            raw_header_fields=tuple(parts), raw_data_tail=data[pos:],
        ), data

    # ---------- 序列化 ----------

    def build_data(self) -> bytes:
        out = bytearray()
        out += _HDR.pack(self.data_version, self.cursor_x, self.cursor_y,
                         self.cursor_target_area, self.dragbox_x, self.dragbox_y,
                         self.primary_area_index, len(self.areas))
        for a in self.areas:
            out += _AREA.pack(a.index, a.parent_index, a.tropic_anchor, a.area_segments,
                              a.anchor_x, a.anchor_y, a.width, a.height)
        out += struct.pack("<L", len(self.buildings))
        for b in self.buildings:
            ax2, ay2, az2 = b._anchor2()
            out += _BLD.pack(
                b.index, b.area_index, b.x, b.y, b.z, ax2, ay2, az2, b.yaw, b.yaw2,
                b.item_id, b.model_index, b.output_object_index, b.input_object_index,
                b.output_to_slot, b.input_from_slot, b.output_from_slot, b.input_to_slot,
                b.output_offset, b.input_offset, b.recipe_id, b.filter_id, len(b.parameters),
            )
            for p in b.parameters:
                out += struct.pack("<L", p & 0xFFFFFFFF)
        # 保留已支持版本的附加字段，避免平移后丢掉尚未建模的尾段。
        out += self.raw_data_tail
        return bytes(out)

    def _build_header(self) -> str:
        # 新版的作者、版本、外部字段以及未知扩展沿用原文，只改有变化的字段。
        desc_index = 11 if self.raw_header_version == "0" else 14
        parts = list(self.raw_header_fields)
        if not parts or parts[0] != self.raw_header_version:
            parts = [""] * (desc_index + 1)
            parts[0] = self.raw_header_version
            parts[7] = "0"
        if len(self.icons) != 5:
            raise BlueprintError("蓝图头部需要 5 个图标字段")
        parts[1:7] = [str(self.layout), *map(str, self.icons)]
        # datetime 只精确到微秒，时间没改时保留原始的 100 ns 尾数。
        micros = (self.timestamp - _EPOCH) // datetime.timedelta(microseconds=1)
        if not parts[8] or int(parts[8]) // 10 != micros:
            parts[8] = str(micros * 10)
        parts[9] = self.game_version
        for index, value in ((10, self.short_desc), (desc_index, self.long_desc)):
            old = parts[index] if index < len(parts) else ""
            if value != urllib.parse.unquote(old):
                if index >= len(parts):
                    parts.extend([""] * (index + 1 - len(parts)))
                parts[index] = urllib.parse.quote(value)
        return PREFIX + ",".join(parts)

    def serialize(self) -> str:
        head = self._build_header()
        data = gzip.compress(self.build_data(), mtime=0)
        b64 = base64.b64encode(data).decode("ascii")
        body = head + '"' + b64
        return body + '"' + md5f(body.encode("utf-8"))

    # ---------- 文件 ----------

    @classmethod
    def read_file(cls, path: str, verify: bool = True) -> "Blueprint":
        try:
            return cls.parse(read_blueprint_bytes(path).decode("utf-8"), verify=verify)
        except UnicodeDecodeError as exc:
            raise BlueprintError("蓝图文件需要使用 UTF-8 编码。") from exc

    def write_file(self, path: str | Path) -> None:
        """完整写入临时文件后再替换，编码或写入失败时保留原文件。"""
        payload = self.serialize().encode("utf-8")
        target = Path(path)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp) / "blueprint"
            staged.write_bytes(payload)
            if target.is_file():
                staged.chmod(target.stat().st_mode & 0o777)
            staged.replace(target)

    # ---------- 辅助 ----------

    def bounds(self) -> tuple[float, float, float, float, float, float]:
        if not self.buildings:
            return (0, 0, 0, 0, 0, 0)
        xs = [b.x for b in self.buildings]
        ys = [b.y for b in self.buildings]
        zs = [b.z for b in self.buildings]
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    def summary(self) -> dict[str, Any]:
        import collections
        cnt = collections.Counter(b.item_id for b in self.buildings)
        x0, y0, z0, x1, y1, z1 = self.bounds()
        return {
            "名称": self.short_desc,
            "游戏版本": self.game_version,
            "数据版本": self.data_version,
            "生成时间": self.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "区域数": len(self.areas),
            "建筑数": len(self.buildings),
            "包围盒": f"{x1 - x0:.2f} x {y1 - y0:.2f} x {z1 - z0:.2f}",
            "类型分布": dict(cnt.most_common(12)),
        }
