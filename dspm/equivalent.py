"""戴森球当量仅来自明确填写或标题后缀，不依据游戏数据猜测。"""

from __future__ import annotations

import re

_SUFFIX = re.compile(r"(?<!-)--([0-9]+)\Z")
_MAX = str(2**63 - 1)
DYSON_TITLE_LIMIT = 255  # 导入时保留完整文件名中的标题，避免截断后误读数字。


def _number(digits: str) -> int | None:
    digits = digits.lstrip("0") or "0"
    # 先比较长度，超长的旧标题也不会触发 Python 十进制转换限制或 SQLite 溢出。
    if (len(digits), digits) > (len(_MAX), _MAX):
        return None
    return int(digits)


def title_equivalent(title: str) -> tuple[int | None, str | None]:
    match = _SUFFIX.search(title) if isinstance(title, str) else None
    if not match:
        return None, None
    value = _number(match[1])
    return value, "title" if value is not None else "overflow"


def manual_equivalent(raw) -> int | None:
    if raw is None or isinstance(raw, str) and not raw.strip():
        return None
    if type(raw) is int and 0 <= raw <= 2**63 - 1:
        return raw
    if isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw.strip()):
        value = _number(raw.strip())
        if value is not None:
            return value
    raise ValueError(f"戴森球当量须为 0 至 {_MAX} 的整数，或留空按标题识别。")


def equivalent_fields(kind: str, title: str, manual=None) -> tuple[int | None, str | None]:
    value = manual_equivalent(manual)
    if kind != "dyson_sphere":
        if value is not None:
            raise ValueError("只有戴森球蓝图可以填写当量。")
        return None, None
    return (value, "manual") if value is not None else title_equivalent(title)


def equivalent_filter(raw) -> str:
    if raw in ("known", "unknown", "overflow"):
        return raw
    value = manual_equivalent(raw)
    return "" if value is None else str(value)
