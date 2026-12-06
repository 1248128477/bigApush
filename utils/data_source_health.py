# -*- coding: utf-8 -*-
"""
数据源健康检查模块

为每个外部数据源做轻量探测，返回可用性、响应耗时、错误信息。
可作为推送前的健康门禁，也可由 Web 仪表盘展示。
"""
import time
import logging
from datetime import datetime
from typing import Dict, List, Any

import requests

logger = logging.getLogger(__name__)

SOURCES = [
    ("腾讯行情", "https://qt.gtimg.cn/q=sh000001", 5),
    ("新浪财经", "https://hq.sinajs.cn/list=sh000001", 5),
    ("东方财富", "https://push2.eastmoney.com/api/qt/stock/get?secid=1.000001&fields=f43,f57", 5),
    ("新浪快讯", "https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=1&page=1", 8),
]


def _probe(name: str, url: str, timeout: int) -> Dict[str, Any]:
    start = time.time()
    result = {
        "name": name,
        "url": url,
        "status": "unknown",
        "latency_ms": None,
        "error": "",
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://finance.sina.com.cn",
        }
        resp = requests.get(url, timeout=timeout, headers=headers)
        result["latency_ms"] = round((time.time() - start) * 1000)
        if resp.status_code == 200 and len(resp.content) > 0:
            result["status"] = "ok"
        else:
            result["status"] = "degraded"
            result["error"] = f"HTTP {resp.status_code}, {len(resp.content)} bytes"
    except Exception as e:
        result["status"] = "failed"
        result["error"] = str(e)[:200]
        result["latency_ms"] = round((time.time() - start) * 1000)
    return result


def check_all_sources() -> List[Dict[str, Any]]:
    """并行探测全部数据源，返回健康状态列表。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    results = []
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        futures = [ex.submit(_probe, *s) for s in SOURCES]
        for f in as_completed(futures):
            try:
                results.append(f.result())
            except Exception as e:
                logger.warning(f"健康检查异常: {e}")
    return results


def healthy_source_count() -> int:
    return sum(1 for r in check_all_sources() if r["status"] == "ok")


def alert_if_unhealthy(threshold: int = 2) -> str:
    """若健康数据源少于 threshold，返回告警文本（供推送使用）。"""
    results = check_all_sources()
    ok = sum(1 for r in results if r["status"] == "ok")
    if ok >= threshold:
        return ""
    lines = ["⚠️ 数据源健康告警", f"  可用数据源: {ok}/{len(results)}"]
    for r in results:
        if r["status"] != "ok":
            lines.append(f"  ❌ {r['name']}: {r['error']}")
    return "\n".join(lines)


if __name__ == '__main__':
    for r in check_all_sources():
        print(f"{r['status']:>8}  {r['name']:<10} {r['latency_ms']}ms  {r['error']}")
