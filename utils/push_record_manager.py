# -*- coding: utf-8 -*-
"""
推送记录管理器

功能：
- 记录每次推送（收盘选股 / 早间新闻 / 晚间新闻）
- 幂等保护：同一天同类型推送成功过就不再重复推送
- 总记录统计、按日查询、按类型查询

数据库：data/push_records.db（独立于选股库，避免互相影响）
"""
import sqlite3
import logging
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any

from utils.beijing_time import beijing_now, beijing_date_str, beijing_time_str

logger = logging.getLogger(__name__)

DB_PATH = Path("data/push_records.db")


class PushRecordManager:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS push_record (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    push_type VARCHAR(30) NOT NULL,
                    push_date DATE NOT NULL,
                    push_time DATETIME NOT NULL,
                    title VARCHAR(200),
                    stock_count INTEGER DEFAULT 0,
                    status VARCHAR(20) NOT NULL DEFAULT 'success',
                    content_summary TEXT,
                    error_msg TEXT,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(push_type, push_date, status)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_push_type ON push_record(push_type)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_push_date ON push_record(push_date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_push_status ON push_record(status)")

    # ---------- 写入 ----------
    def record_push(
        self,
        push_type: str,
        push_date: str,
        title: str = "",
        stock_count: int = 0,
        status: str = "success",
        content_summary: str = "",
        error_msg: str = "",
    ) -> int:
        """记录一次推送，返回记录 id。"""
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO push_record
                   (push_type, push_date, push_time, title, stock_count,
                    status, content_summary, error_msg)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    push_type, push_date, beijing_time_str(),
                    title, stock_count, status, content_summary, error_msg,
                ),
            )
            return cur.lastrowid

    def should_push(self, push_type: str, push_date: str) -> bool:
        """幂等判断：当天该类型是否已有成功推送。"""
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT id FROM push_record WHERE push_type=? AND push_date=? AND status='success' LIMIT 1",
                (push_type, push_date),
            )
            return cur.fetchone() is None

    # ---------- 查询 ----------
    def get_records(
        self,
        push_type: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        per_page: int = 50,
    ) -> Dict[str, Any]:
        """分页查询推送记录。"""
        where, args = [], []
        if push_type:
            where.append("push_type=?")
            args.append(push_type)
        if start_date:
            where.append("push_date>=?")
            args.append(start_date)
        if end_date:
            where.append("push_date<=?")
            args.append(end_date)
        if status:
            where.append("status=?")
            args.append(status)
        wsql = " WHERE " + " AND ".join(where) if where else ""

        with self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM push_record{wsql}", args
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM push_record{wsql} ORDER BY push_date DESC, push_time DESC LIMIT ? OFFSET ?",
                args + [per_page, (page - 1) * per_page],
            ).fetchall()
        return {
            "total": total,
            "page": page,
            "per_page": per_page,
            "data": [dict(r) for r in rows],
        }

    def get_daily_summary(self, days: int = 30) -> List[Dict[str, Any]]:
        """按天汇总推送情况（含每天各类型次数、股票数）。"""
        start = (beijing_now().date() - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT push_date,
                          COUNT(*) AS push_count,
                          SUM(CASE WHEN push_type='selection' THEN 1 ELSE 0 END) AS selection_count,
                          SUM(CASE WHEN push_type='morning' THEN 1 ELSE 0 END) AS morning_count,
                          SUM(CASE WHEN push_type='evening' THEN 1 ELSE 0 END) AS evening_count,
                          SUM(stock_count) AS total_stocks,
                          SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success_count,
                          SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_count
                   FROM push_record
                   WHERE push_date>=?
                   GROUP BY push_date
                   ORDER BY push_date DESC""",
                (start,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> Dict[str, Any]:
        """总记录统计。"""
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM push_record").fetchone()[0]
            success = conn.execute(
                "SELECT COUNT(*) FROM push_record WHERE status='success'"
            ).fetchone()[0]
            failed = total - success
            by_type = {}
            for r in conn.execute(
                "SELECT push_type, COUNT(*) c FROM push_record GROUP BY push_type"
            ).fetchall():
                by_type[r["push_type"]] = r["c"]
            first = conn.execute(
                "SELECT MIN(push_date) FROM push_record"
            ).fetchone()[0]
            last = conn.execute(
                "SELECT MAX(push_date) FROM push_record"
            ).fetchone()[0]
            total_stocks = conn.execute(
                "SELECT SUM(stock_count) FROM push_record WHERE push_type='selection'"
            ).fetchone()[0] or 0
        return {
            "total": total,
            "success": success,
            "failed": failed,
            "success_rate": round(success / total * 100, 1) if total else 0,
            "by_type": by_type,
            "first_date": first,
            "last_date": last,
            "total_stocks": total_stocks,
        }

    def cleanup_old(self, keep_days: int = 365) -> int:
        """清理超过 N 天的旧记录，返回删除条数。"""
        cutoff = (beijing_now().date() - timedelta(days=keep_days)).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM push_record WHERE push_date<?", (cutoff,))
            return cur.rowcount


# 单例
_instance: Optional[PushRecordManager] = None


def get_push_record_manager() -> PushRecordManager:
    global _instance
    if _instance is None:
        _instance = PushRecordManager()
    return _instance


if __name__ == '__main__':
    m = PushRecordManager()
    print("统计:", m.get_stats())
    print("今日需推送:", m.should_push('selection', beijing_date_str()))
