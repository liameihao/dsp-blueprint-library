"""蓝图生产速度的存储单位为每分钟。"""

from __future__ import annotations

MAX_RECIPE_ROWS = 30


def rate_text(per_minute, pref: str = "min") -> str:
    """把库里的每分钟产量按当前偏好显示。"""
    suffix = "秒" if pref == "sec" else "分"
    return f"{rate_display_value(per_minute, pref):.12g} /{suffix}"


def rate_display_value(per_minute, pref: str) -> float:
    v = float(per_minute or 0)
    return v / 60 if pref == "sec" else v


def rate_to_min(value, pref: str) -> float:
    v = float(value or 0)
    return v * 60 if pref == "sec" else v
