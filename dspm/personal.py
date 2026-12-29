"""账号私有的蓝图收藏和可选浏览记录，独立于订阅、使用和积分。"""

from __future__ import annotations

import time

HISTORY_LIMIT = 100

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_favorites (
    user_id INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE INDEX IF NOT EXISTS idx_favorites_latest ON user_favorites(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS blueprint_history (
    user_id INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE INDEX IF NOT EXISTS idx_history_latest ON blueprint_history(user_id, created_at DESC);
"""


def _history_key(uid: int) -> str:
    # 与其他本机偏好一起从便携备份移除，恢复副本后重新选择是否记录。
    return f"record_history:{uid}"


def _enabled(c, uid: int) -> bool:
    return c.execute("SELECT 1 FROM settings WHERE key=? AND value='1'",
                     (_history_key(uid),)).fetchone() is not None


def detail_state(store, uid: int, bid: int) -> dict:
    with store.conn() as c:
        saved = c.execute("SELECT 1 FROM user_favorites WHERE user_id=? AND blueprint_id=?",
                          (uid, bid)).fetchone()
        return {"favorited": bool(saved), "history_enabled": _enabled(c, uid)}


def set_recording(store, uid: int, enabled: bool) -> None:
    store.set_setting(_history_key(uid), "1" if enabled else "0")


def favorite(store, uid: int, bid: int, on: bool) -> bool:
    """重复点击收藏不改变原收藏时间。取消收藏不要求原图仍然上架。"""
    with store.conn() as c:
        if not on:
            c.execute("DELETE FROM user_favorites WHERE user_id=? AND blueprint_id=?", (uid, bid))
            return False
        c.execute("""INSERT OR IGNORE INTO user_favorites(user_id,blueprint_id,created_at)
                     SELECT ?,id,? FROM blueprints WHERE id=? AND status='published'""",
                  (uid, int(time.time()), bid))
        return c.execute("""SELECT 1 FROM user_favorites f JOIN blueprints b ON b.id=f.blueprint_id
                            WHERE f.user_id=? AND b.id=? AND b.status='published'""",
                         (uid, bid)).fetchone() is not None


def record_visit(store, uid: int, bid: int) -> bool:
    """只记录已启用账号的已上架蓝图。重复访问置顶，同秒访问按写入次序排序。"""
    with store.conn() as c:
        c.execute("PRAGMA busy_timeout=250")
        cur = c.execute("""INSERT OR REPLACE INTO blueprint_history(user_id,blueprint_id,created_at)
                           SELECT ?,id,? FROM blueprints WHERE id=? AND status='published'
                           AND EXISTS (SELECT 1 FROM settings WHERE key=? AND value='1')""",
                        (uid, int(time.time()), bid, _history_key(uid)))
        if not cur.rowcount:
            return False
        c.execute("""DELETE FROM blueprint_history WHERE user_id=? AND rowid IN (
                     SELECT rowid FROM blueprint_history WHERE user_id=?
                     ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)""",
                  (uid, uid, HISTORY_LIMIT))
        return True


def forget(store, uid: int, bid: int | None = None) -> int:
    with store.conn() as c:
        if bid is None:
            return c.execute("DELETE FROM blueprint_history WHERE user_id=?", (uid,)).rowcount
        return c.execute("DELETE FROM blueprint_history WHERE user_id=? AND blueprint_id=?",
                         (uid, bid)).rowcount


def list_personal(store, uid: int, *, history: bool, page: int = 1, page_size: int = 20,
                  q: str = "", kind: str = "") -> dict:
    """只返回当前账号可见的列表字段，不读预览、原件或配方明细。"""
    table = "blueprint_history" if history else "user_favorites"
    source = (f" FROM {table} p JOIN blueprints b ON b.id=p.blueprint_id"
              " WHERE p.user_id=? AND b.status='published'")
    args = [uid]
    if kind:
        source += " AND b.kind=?"
        args.append(kind)
    if q:
        source += " AND (instr(lower(b.title),lower(?)) OR instr(lower(b.author_name),lower(?)))"
        args.extend((q, q))
    size = max(1, min(50, page_size))
    with store.conn() as c:
        c.execute("BEGIN")
        total = c.execute("SELECT COUNT(*)" + source, args).fetchone()[0]
        pages = max(1, (total + size - 1) // size)
        page = max(1, min(page, pages))
        rows = c.execute("""SELECT b.id,b.title,b.author_name,b.kind,b.game_version,b.category,
                            p.created_at AS saved_at, EXISTS(
                                SELECT 1 FROM user_favorites f
                                WHERE f.user_id=p.user_id AND f.blueprint_id=p.blueprint_id
                            ) AS favorited""" + source +
                         " ORDER BY p.created_at DESC,p.rowid DESC LIMIT ? OFFSET ?",
                         [*args, size, (page - 1) * size]).fetchall()
        return {"items": [dict(row, favorited=bool(row["favorited"])) for row in rows],
                "total": total, "page": page, "pages": pages, "page_size": size,
                "history_enabled": _enabled(c, uid), "history_limit": HISTORY_LIMIT}
