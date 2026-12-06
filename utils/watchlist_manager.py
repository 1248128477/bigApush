# -*- coding: utf-8 -*-
"""
自选股跟踪管理器

- 添加/删除自选股
- 计算每只自选股的支撑位与买点信号（复用已有能力）
- 数据存于 data/watchlist.db
"""
import sqlite3
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional

from utils.beijing_time import beijing_time_str

logger = logging.getLogger(__name__)

DB_PATH = Path("data/watchlist.db")


class WatchlistManager:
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
                CREATE TABLE IF NOT EXISTS watchlist (
                    code VARCHAR(20) PRIMARY KEY,
                    name VARCHAR(50),
                    note TEXT,
                    added_at DATETIME NOT NULL
                )
            """)

    def add(self, code: str, name: str = "", note: str = "") -> bool:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO watchlist (code, name, note, added_at) VALUES (?,?,?,?)",
                (code, name, note, beijing_time_str()),
            )
        return True

    def remove(self, code: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM watchlist WHERE code=?", (code,))
        return True

    def list(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM watchlist ORDER BY added_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_signals(self) -> List[Dict[str, Any]]:
        """对自选股计算支撑位与买点信号。"""
        signals = []
        try:
            from utils.db_manager import DBManager
            from utils.support_level_calculator import get_support_level_manager
            from utils.buy_signal_judger import get_buy_signal_manager

            db = DBManager()
            mgr = get_support_level_manager()
            buy_mgr = get_buy_signal_manager()
            for item in self.list():
                code = item['code']
                sig = dict(item)
                sig.update({'support': None, 'can_buy': False, 'reason': '', 'price': None})
                try:
                    df = db.read_stock(code)
                    if df is not None and not df.empty:
                        df = df.sort_values('date').reset_index(drop=True)
                        last = df.iloc[-1]
                        sig['price'] = float(last.get('close', 0))
                        support = mgr.calculate_support_level('trend_resonance_reversal', df)
                        ok, reason = buy_mgr.judge_buy_signal('trend_resonance_reversal', df, support)
                        sig.update({'support': round(support, 2), 'can_buy': bool(ok), 'reason': reason})
                except Exception as e:
                    sig['reason'] = f"计算失败: {e}"
                signals.append(sig)
        except Exception as e:
            logger.warning(f"自选股信号计算失败: {e}")
        return signals


_instance: Optional[WatchlistManager] = None


def get_watchlist_manager() -> WatchlistManager:
    global _instance
    if _instance is None:
        _instance = WatchlistManager()
    return _instance


if __name__ == '__main__':
    m = WatchlistManager()
    print("自选股:", m.list())
