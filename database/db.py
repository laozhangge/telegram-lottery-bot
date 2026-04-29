"""
数据库模块
负责 SQLite 连接、初始化、所有数据读写操作
"""

import sqlite3
import json
import os
from datetime import datetime
from typing import Optional, Any
from contextlib import contextmanager
import logging

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self):
        """提供数据库连接的上下文管理器"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        # 开启外键约束，确保 ON DELETE CASCADE 生效
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        """初始化数据库表结构"""
        with self._conn() as conn:
            cursor = conn.cursor()

            # 群组成员表（记录群组创建者和管理员，用于权限判定）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS group_admins (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id         BIGINT NOT NULL,
                    user_id         BIGINT NOT NULL,
                    username        TEXT,
                    full_name       TEXT NOT NULL DEFAULT '',
                    role            TEXT NOT NULL,
                    appointed_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(chat_id, user_id)
                )
            """)

            # 抽奖活动表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lotteries (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id             BIGINT NOT NULL,
                    channel_id          BIGINT,
                    mode                TEXT NOT NULL,
                    title               TEXT NOT NULL,
                    min_participants    INTEGER NOT NULL DEFAULT 1,
                    status              TEXT NOT NULL DEFAULT 'active',
                    scheduled_at        DATETIME,
                    drawn_at            DATETIME,
                    cancel_reason       TEXT,
                    created_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
                    created_by          BIGINT NOT NULL
                )
            """)

            # 奖项配置表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS prize_levels (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    lottery_id      INTEGER NOT NULL REFERENCES lotteries(id) ON DELETE CASCADE,
                    level           INTEGER NOT NULL,
                    name            TEXT NOT NULL,
                    quantity        INTEGER NOT NULL DEFAULT 1
                )
            """)

            # 参与者表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS participations (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    lottery_id      INTEGER NOT NULL REFERENCES lotteries(id) ON DELETE CASCADE,
                    user_id         BIGINT NOT NULL,
                    username        TEXT,
                    full_name       TEXT NOT NULL,
                    joined_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(lottery_id, user_id)
                )
            """)

            # 中奖记录表（lottery_id 带 CASCADE DELETE，删除抽奖时自动清理）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS winners (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    lottery_id      INTEGER NOT NULL REFERENCES lotteries(id) ON DELETE CASCADE,
                    user_id         BIGINT NOT NULL,
                    username        TEXT,
                    full_name       TEXT NOT NULL,
                    prize_level     INTEGER NOT NULL,
                    prize_name      TEXT NOT NULL,
                    notified        BOOLEAN DEFAULT FALSE,
                    notified_at      DATETIME,
                    UNIQUE(lottery_id, user_id, prize_level)
                )
            """)

            # 用户参与历史（lottery_id 带 CASCADE DELETE，删除抽奖时自动清理）
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_history (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id         BIGINT NOT NULL,
                    lottery_id      INTEGER NOT NULL REFERENCES lotteries(id) ON DELETE CASCADE,
                    result          TEXT,
                    prize           TEXT,
                    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 索引
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_participations_lottery ON participations(lottery_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_participations_user ON participations(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_winners_lottery ON winners(lottery_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_winners_user ON winners(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_winners_lottery_user ON winners(lottery_id, user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_history_user ON user_history(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_lotteries_status ON lotteries(status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_group_admins_chat ON group_admins(chat_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_group_admins_user ON group_admins(user_id)")

            conn.commit()

        logger.info(f"Database initialized at {self.db_path}")

    # ─────────────────────────────────────────────────────────────
    # 群组管理员相关
    # ─────────────────────────────────────────────────────────────

    def upsert_group_admin(self, chat_id: int, user_id: int, username: str, full_name: str, role: str):
        """插入或更新群组管理员"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO group_admins (chat_id, user_id, username, full_name, role)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = excluded.full_name,
                    role = excluded.role
            """, (chat_id, user_id, username, full_name, role))

    def is_admin(self, user_id: int, chat_id: int) -> bool:
        """判定用户是否为该群组的管理员或创建者"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM group_admins WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id)
            )
            return cursor.fetchone() is not None

    def is_admin_by_user(self, user_id: int) -> bool:
        """判定用户是否为管理员（只看user_id，不限群组）"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM group_admins WHERE user_id = ? AND role IN ('creator', 'admin')",
                (user_id,)
            )
            return cursor.fetchone() is not None

    def get_group_admins(self, chat_id: int) -> list[dict]:
        """获取指定群组的所有管理员"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT user_id, username, full_name, role FROM group_admins WHERE chat_id = ?",
                (chat_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def clear_group_admins(self, chat_id: int):
        """清空指定群组的管理员（重新同步前调用）"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM group_admins WHERE chat_id = ?", (chat_id,))

    # ─────────────────────────────────────────────────────────────
    # 抽奖活动相关
    # ─────────────────────────────────────────────────────────────

    def create_lottery(
        self,
        chat_id: int,
        channel_id: Optional[int],
        mode: str,
        title: str,
        min_participants: int,
        scheduled_at: Optional[datetime],
        created_by: int
    ) -> int:
        """创建抽奖活动，返回 lottery_id"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO lotteries (chat_id, channel_id, mode, title, min_participants, scheduled_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (chat_id, channel_id, mode, title, min_participants, scheduled_at, created_by))
            return cursor.lastrowid

    def add_prize_level(self, lottery_id: int, level: int, name: str, quantity: int):
        """添加奖项"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO prize_levels (lottery_id, level, name, quantity)
                VALUES (?, ?, ?, ?)
            """, (lottery_id, level, name, quantity))

    def get_lottery(self, lottery_id: int) -> Optional[dict]:
        """获取单个抽奖详情"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM lotteries WHERE id = ?", (lottery_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_active_lotteries(self, chat_id: int) -> list[dict]:
        """获取指定群组所有进行中的抽奖"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lotteries WHERE chat_id = ? AND status = 'active' ORDER BY created_at DESC",
                (chat_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_active_lotteries_with_schedule(self) -> list[dict]:
        """获取所有设置了定时开奖且状态为进行中的抽奖"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lotteries WHERE status = 'active' AND scheduled_at IS NOT NULL"
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_completed_lotteries(self, chat_id: int, page: int = 1, limit: int = 10) -> list[dict]:
        """获取历史抽奖记录（分页）"""
        offset = (page - 1) * limit
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM lotteries
                WHERE chat_id = ? AND status IN ('completed', 'cancelled')
                ORDER BY drawn_at DESC
                LIMIT ? OFFSET ?
            """, (chat_id, limit, offset))
            return [dict(row) for row in cursor.fetchall()]

    def get_completed_lotteries_count(self, chat_id: int) -> int:
        """获取历史抽奖总数"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COUNT(*) FROM lotteries
                WHERE chat_id = ? AND status IN ('completed', 'cancelled')
            """, (chat_id,))
            return cursor.fetchone()[0]

    def update_lottery_status(
        self,
        lottery_id: int,
        status: str,
        drawn_at: Optional[datetime] = None,
        cancel_reason: Optional[str] = None
    ):
        """更新抽奖状态"""
        with self._conn() as conn:
            cursor = conn.cursor()
            if drawn_at:
                cursor.execute(
                    "UPDATE lotteries SET status = ?, drawn_at = ? WHERE id = ?",
                    (status, drawn_at, lottery_id)
                )
            elif cancel_reason:
                cursor.execute(
                    "UPDATE lotteries SET status = ?, cancel_reason = ? WHERE id = ?",
                    (status, cancel_reason, lottery_id)
                )
            else:
                cursor.execute(
                    "UPDATE lotteries SET status = ? WHERE id = ?",
                    (status, lottery_id)
                )


    def update_lottery_status_if_active(
        self,
        lottery_id: int,
        new_status: str
    ) -> bool:
        """
        原子地将状态从 'active' 更新为 new_status。
        返回 True 表示更新成功（获得了锁），False 表示状态已不是 active。
        """
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE lotteries SET status = ? WHERE id = ? AND status = 'active'",
                (new_status, lottery_id)
            )
            return cursor.rowcount > 0

    def get_prizes(self, lottery_id: int) -> list[dict]:
        """获取某抽奖的所有奖项（按等级排序）"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM prize_levels WHERE lottery_id = ? ORDER BY level",
                (lottery_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_prize_name(self, lottery_id: int, level: int) -> str:
        """获取指定奖项名称"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM prize_levels WHERE lottery_id = ? AND level = ?",
                (lottery_id, level)
            )
            row = cursor.fetchone()
            return row['name'] if row else ''

    # ─────────────────────────────────────────────────────────────
    # 参与者相关
    # ─────────────────────────────────────────────────────────────

    def add_participation(self, lottery_id: int, user_id: int, username: str, full_name: str) -> bool:
        """
        添加参与者（防重复）
        返回 True 表示添加成功，False 表示已存在
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO participations (lottery_id, user_id, username, full_name)
                    VALUES (?, ?, ?, ?)
                """, (lottery_id, user_id, username, full_name))
                return True
        except sqlite3.IntegrityError:
            return False  # 已参与

    def get_participants(self, lottery_id: int) -> list[dict]:
        """获取某抽奖的所有参与者"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT user_id, username, full_name FROM participations WHERE lottery_id = ?",
                (lottery_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_participation(self, lottery_id: int, user_id: int) -> Optional[dict]:
        """获取指定用户的参与记录"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM participations WHERE lottery_id = ? AND user_id = ?",
                (lottery_id, user_id)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_participation_count(self, lottery_id: int) -> int:
        """获取某抽奖的参与人数"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) as cnt FROM participations WHERE lottery_id = ?",
                (lottery_id,)
            )
            return cursor.fetchone()['cnt']

    def is_participated(self, lottery_id: int, user_id: int) -> bool:
        """检查用户是否已参与"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM participations WHERE lottery_id = ? AND user_id = ?",
                (lottery_id, user_id)
            )
            return cursor.fetchone() is not None

    # ─────────────────────────────────────────────────────────────
    # 中奖记录相关
    # ─────────────────────────────────────────────────────────────

    def add_winner(
        self,
        lottery_id: int,
        user_id: int,
        username: str,
        full_name: str,
        prize_level: int,
        prize_name: str
    ):
        """添加中奖记录"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT OR IGNORE INTO winners (lottery_id, user_id, username, full_name, prize_level, prize_name)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (lottery_id, user_id, username, full_name, prize_level, prize_name))

    def get_winners(self, lottery_id: int) -> list[dict]:
        """获取某抽奖的所有中奖者"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM winners WHERE lottery_id = ? ORDER BY prize_level",
                (lottery_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_winner_user_ids(self, lottery_id: int) -> set[int]:
        """获取某抽奖所有中奖者user_id集合"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id FROM winners WHERE lottery_id = ?", (lottery_id,))
            return {row['user_id'] for row in cursor.fetchall()}

    def mark_winner_notified(self, lottery_id: int, user_id: int, prize_level: int):
        """标记中奖者已通知"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE winners SET notified = TRUE, notified_at = ? 
                WHERE lottery_id = ? AND user_id = ? AND prize_level = ?
            """, (datetime.now(), lottery_id, user_id, prize_level))

    # ─────────────────────────────────────────────────────────────
    # 用户历史记录
    # ─────────────────────────────────────────────────────────────

    def add_user_history(self, user_id: int, lottery_id: int, result: str, prize: str = None):
        """添加用户参与历史"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO user_history (user_id, lottery_id, result, prize)
                VALUES (?, ?, ?, ?)
            """, (user_id, lottery_id, result, prize))

    def get_user_history(self, user_id: int, limit: int = 10, offset: int = 0) -> list[dict]:
        """获取用户的参与历史"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT uh.*, l.title, l.mode, l.status as lottery_status
                FROM user_history uh
                JOIN lotteries l ON l.id = uh.lottery_id
                WHERE uh.user_id = ?
                ORDER BY uh.created_at DESC
                LIMIT ? OFFSET ?
            """, (user_id, limit, offset))
            return [dict(row) for row in cursor.fetchall()]

    def update_user_history_result(self, user_id: int, lottery_id: int, result: str, prize: str = None):
        """更新用户参与历史结果"""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE user_history SET result = ?, prize = ?
                WHERE user_id = ? AND lottery_id = ?
            """, (result, prize, user_id, lottery_id))
