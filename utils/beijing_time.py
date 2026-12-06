# -*- coding: utf-8 -*-
"""
北京时间工具模块（统一时间基准）

背景：
- GitHub Actions Runner 的系统时区是 UTC，cron 表达式也按 UTC 解释。
- 项目里大量使用 datetime.now()，在云端会拿到 UTC 时间，而 A 股的所有判断
  （15:00 收盘、9:30 开盘、交易日日期）都必须按北京时间。
- 本模块提供一套「无论运行在 UTC 还是本地环境，都返回北京时间」的函数。

用法：
    from utils.beijing_time import beijing_now, beijing_today, beijing_time_str
    now = beijing_now()          # aware datetime (Asia/Shanghai)
    today = beijing_today()      # date
    ts = beijing_time_str()      # "2026-12-04 20:30:00"
"""
from datetime import datetime, date, time, timedelta, timezone
from typing import Optional

try:
    from zoneinfo import ZoneInfo  # Python 3.9+
    BEIJING_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover - 极老版本 Python 兜底
    BEIJING_TZ = timezone(timedelta(hours=8))

#: 北京时间 UTC 偏移（秒）
UTC_OFFSET = 8 * 3600


def beijing_now() -> datetime:
    """返回当前的北京时间（带 Asia/Shanghai 时区信息）。"""
    return datetime.now(BEIJING_TZ)


def beijing_today() -> date:
    """返回北京时间的今天日期。"""
    return beijing_now().date()


def beijing_time_obj() -> time:
    """返回北京时间的时间部分。"""
    return beijing_now().timetz().replace(tzinfo=None)


def beijing_time_str(fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """返回格式化后的北京时间字符串。"""
    return beijing_now().strftime(fmt)


def beijing_date_str() -> str:
    """返回北京时间日期字符串 YYYY-MM-DD。"""
    return beijing_now().strftime("%Y-%m-%d")


def to_beijing(dt: datetime) -> datetime:
    """把任意 datetime 转成北京时间。

    - naive datetime 视为 UTC（GitHub Actions 场景）
    - aware datetime 按原时区转换
    """
    if dt is None:
        return beijing_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BEIJING_TZ)


def utc_to_beijing_str(dt: datetime, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """把 UTC datetime 转成北京时间字符串。"""
    return to_beijing(dt).strftime(fmt)


def is_market_open(dt: Optional[datetime] = None) -> bool:
    """判断给定时刻（默认当前）是否处于 A 股交易时段（09:30-11:30, 13:00-15:00）。"""
    now = to_beijing(dt) if dt else beijing_now()
    t = now.time()
    return (time(9, 30) <= t <= time(11, 30)) or (time(13, 0) <= t <= time(15, 0))


def is_after_close(dt: Optional[datetime] = None) -> bool:
    """判断给定时刻（默认当前）是否已过 15:00 收盘。"""
    now = to_beijing(dt) if dt else beijing_now()
    return now.time() >= time(15, 0)


def cron_utc_to_beijing(cron: str) -> str:
    """把 UTC cron 表达式转成人话版北京时间说明，用于日志/文档。

    仅支持标准的 5 段 cron（分 时 日 月 周），复杂表达式返回原文。
    """
    parts = cron.strip().split()
    if len(parts) != 5:
        return cron
    minute, hour = parts[0], parts[1]
    if not minute.isdigit() or not hour.isdigit():
        return cron
    bh = (int(hour) + 8) % 24
    return f"{cron}  (北京时间 {bh:02d}:{int(minute):02d})"
