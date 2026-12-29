"""个人资料的输入与显示规则。昵称按 Unicode 码点计数，登录账号保留原有长度限制。"""

from __future__ import annotations

MAX_NICKNAME = 8
DEFAULT_HINT = f"留空使用登录账号的前 {MAX_NICKNAME} 个字符"


class NicknameError(ValueError):
    pass


def nickname(value: str, *, username: str = "", current: str | None = None) -> str:
    """创建时允许留空，改名时保留未改动的旧昵称。显式输入超长时提示用户修改。"""
    if not isinstance(value, str):
        raise NicknameError("昵称须为文本。")
    name = value.strip()
    if not name and username:
        return username[:MAX_NICKNAME]
    if current and name == current.strip():
        return current
    if not 1 <= len(name) <= MAX_NICKNAME:
        raise NicknameError(f"昵称须为 1～{MAX_NICKNAME} 个字符。")
    if any("\ud800" <= ch <= "\udfff" for ch in name):
        raise NicknameError("昵称中包含不完整的字符。")
    return name


def bilibili_uid(value: str | int | None) -> str | None:
    """空串表示清除，None 表示无效。把全角数字等转换为可用于链接的十进制 UID。"""
    if value is None:
        return ""
    uid = str(value).strip()
    if not uid:
        return ""
    if not uid.isdecimal() or len(uid) > 15 or int(uid) == 0:
        return None
    return str(int(uid))
