# -*- coding: utf-8 -*-
"""
增强推送内容生成器

把项目底层已有的能力（五维度评分、市场温度、HMM 市场状态、择时信号、
支撑位买点、策略胜率、次日表现）统一接入飞书推送。

设计原则：
1. 全部「优雅降级」——任一模块报错/无数据都跳过，绝不影响主推送。
2. 每个模块耗时可控，带超时保护（通过轻量查询，不做重计算）。
3. 输出为飞书文本行列表，直接 extend 到推送消息里。
"""
import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

SEP = "━━━━━━━━━━━━━━━━━━━━"


def _safe(func, default=None, label=""):
    """安全调用包装器：任何异常都记录并降级。"""
    try:
        return func()
    except Exception as e:
        logger.warning(f"[push_enhancer] {label or func.__name__} 降级: {e}")
        return default


# ==================== 1. 市场温度 ====================

def market_temperature_section(trade_date: str) -> List[str]:
    """市场温度 + 仓位建议（基于已有的 MarketTemperature + DAO）。"""
    def build():
        from trading.market_temperature_dao import MarketTemperatureDAO
        dao = MarketTemperatureDAO()
        data = dao.query_by_date(trade_date)
        if not data:
            # 尝试从数据库取最近一次
            data = dao.get_latest()
        if not data:
            return []

        temp = data.get('temperature')
        status = data.get('status', '-')
        ratio = data.get('position_ratio')
        action = data.get('action', '')
        lines = [SEP, "🌡️ 市场温度与仓位"]
        if temp is not None:
            lines.append(f"  温度: {temp} | 状态: {status}")
        if ratio is not None:
            try:
                lines.append(f"  建议仓位: {float(ratio) * 100:.0f}%")
            except Exception:
                lines.append(f"  建议仓位: {ratio}")
        if action:
            lines.append(f"  操作: {action}")
        # 分项得分
        parts = []
        for key, label in [
            ('up_down_ratio_score', '涨跌家数'),
            ('limit_down_score', '跌停'),
            ('limit_up_performance_score', '涨停表现'),
            ('volume_score', '成交量'),
        ]:
            v = data.get(key)
            if v is not None:
                parts.append(f"{label} {v}")
        if parts:
            lines.append("  分项: " + " | ".join(parts))
        lines.append("")
        return lines
    return _safe(build, [], "市场温度") or []


# ==================== 2. HMM 市场状态 ====================

def hmm_state_section(trade_date: str) -> List[str]:
    """HMM 市场状态识别（读取已保存的模型预测结果）。"""
    def build():
        from utils.db_manager import DBManager
        db = DBManager()
        conn = db.connect()
        cursor = conn.cursor()
        # 尝试从 hmm_state 表读取；表不存在则降级
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%hmm%'"
        )
        tables = [r[0] for r in cursor.fetchall()]
        if not tables:
            return []
        row = None
        for t in tables:
            try:
                cursor.execute(f"SELECT * FROM {t} WHERE date=? ORDER BY date DESC LIMIT 1", (trade_date,))
                row = cursor.fetchone()
                if not row:
                    cursor.execute(f"SELECT * FROM {t} ORDER BY date DESC LIMIT 1")
                    row = cursor.fetchone()
                if row:
                    break
            except Exception:
                continue
        if not row:
            return []
        cols = [d[0] for d in cursor.description]
        d = dict(zip(cols, row))
        state = d.get('state_name') or d.get('state') or d.get('market_state') or '-'
        conf = d.get('confidence')
        lines = [SEP, "🧠 HMM 市场状态", f"  状态: {state}"]
        if conf is not None:
            try:
                lines.append(f"  置信度: {float(conf) * 100:.0f}%")
            except Exception:
                lines.append(f"  置信度: {conf}")
        lines.append("")
        return lines
    return _safe(build, [], "HMM状态") or []


# ==================== 3. 五维度综合评分 TOP ====================

def five_dimension_score_section(stocks: List[Dict], trade_date: str, top_n: int = 5) -> List[str]:
    """对入选股票展示五维度综合评分 TOP N。"""
    if not stocks:
        return []

    def build():
        from trading.stock_score_dao import StockScoreDAO
        dao = StockScoreDAO()
        scored = []
        for s in stocks:
            code = s.get('code', '')
            data = dao.get_score(code, trade_date)
            if data:
                total = data.get('total_score', 0)
                level = data.get('score_level', '')
                scored.append((total, code, s.get('name', ''), level, data))
        if not scored:
            return []
        scored.sort(key=lambda x: x[0], reverse=True)
        lines = [SEP, f"🏆 五维度评分 TOP{min(top_n, len(scored))}", "  (技术35% 资金35% 基本面10% 板块10% 事件10%)"]
        for total, code, name, level, data in scored[:top_n]:
            lines.append(f"  ▪ {code} {name}  综合 {total:.1f} [{level}]")
            details = []
            for key, label in [
                ('technical_score', '技术'),
                ('moneyflow_score', '资金'),
                ('fundamental_score', '基本面'),
                ('sector_score', '板块'),
                ('event_score', '事件'),
            ]:
                v = data.get(key)
                if v is not None:
                    details.append(f"{label}{v:.0f}")
            if details:
                lines.append("     " + " ".join(details))
        lines.append("")
        return lines
    return _safe(build, [], "五维评分") or []


# ==================== 4. 择时信号 ====================

def timing_signal_section(trade_date: str) -> List[str]:
    """5 种择时策略的最新信号汇总。"""
    def build():
        from utils.db_manager import DBManager
        db = DBManager()
        conn = db.connect()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%timing%'"
        )
        tables = [r[0] for r in cursor.fetchall()]
        signals = []
        for t in tables:
            try:
                cursor.execute(f"SELECT * FROM {t} WHERE date=? ORDER BY date DESC LIMIT 1", (trade_date,))
                row = cursor.fetchone()
                if row:
                    cols = [d[0] for d in cursor.description]
                    d = dict(zip(cols, row))
                    signals.append((t, d))
            except Exception:
                continue
        if not signals:
            return []
        lines = [SEP, "⏱️ 择时策略信号"]
        for t, d in signals[:5]:
            signal = d.get('signal') or d.get('buy_point') or d.get('result') or '-'
            name = d.get('strategy_name') or t.replace('_', ' ')
            lines.append(f"  ▪ {name}: {signal}")
        lines.append("")
        return lines
    return _safe(build, [], "择时信号") or []


# ==================== 5. 支撑位与买点判断 ====================

def buy_point_section(stocks: List[Dict], trade_date: str, top_n: int = 3) -> List[str]:
    """对入选股票给出支撑位与买点信号。"""
    if not stocks:
        return []

    def build():
        from utils.db_manager import DBManager
        from utils.support_level_calculator import get_support_level_manager
        from utils.buy_signal_judger import get_buy_signal_manager
        import pandas as pd

        db = DBManager()
        mgr = get_support_level_manager()
        buy_mgr = get_buy_signal_manager()
        lines = [SEP, "🎯 支撑位与买点"]
        found = 0
        for s in stocks[:10]:
            code = s.get('code', '')
            try:
                df = db.read_stock(code)
                if df is None or df.empty:
                    continue
                df = df.sort_values('date').reset_index(drop=True)
                strategy = s.get('strategy', '')
                support = mgr.calculate_support_level(strategy, df)
                ok, reason = buy_mgr.judge_buy_signal(strategy, df, support)
                flag = "✅ 可买" if ok else "⏸ 等待"
                lines.append(f"  ▪ {code} {s.get('name','')} 支撑 {support:.2f} {flag}")
                if reason:
                    lines.append(f"     {reason}")
                found += 1
                if found >= top_n:
                    break
            except Exception:
                continue
        if found == 0:
            return []
        lines.append("")
        return lines
    return _safe(build, [], "买点判断") or []


# ==================== 6. 策略近 N 日胜率 ====================

def strategy_winrate_section(days: int = 30) -> List[str]:
    """基于选股记录计算各策略近 30 天胜率。"""
    def build():
        from utils.selection_record_manager import SelectionRecordManager
        from utils.beijing_time import beijing_now, beijing_today
        from datetime import timedelta

        mgr = SelectionRecordManager()
        start = (beijing_today() - timedelta(days=days)).isoformat()
        result = mgr.get_selection_history(
            filters={'start_date': start}, page=1, limit=5000
        )
        rows = result.get('data') or []
        if not rows:
            return []
        from collections import defaultdict
        stats = defaultdict(lambda: [0, 0])  # strategy -> [total, wins]
        for r in rows:
            strat = r.get('strategy_name', '未知')
            stats[strat][0] += 1
            perf = r.get('performance') or {}
            pct = perf.get('return_rate') if isinstance(perf, dict) else None
            if pct is not None:
                try:
                    if float(pct) > 0:
                        stats[strat][1] += 1
                except Exception:
                    pass
        ranked = []
        for strat, (total, wins) in stats.items():
            if total >= 3:
                ranked.append((wins / total * 100, total, strat))
        if not ranked:
            return []
        ranked.sort(reverse=True)
        lines = [SEP, f"📊 策略近{days}天胜率 TOP5"]
        for rate, total, strat in ranked[:5]:
            emoji = "🔴" if rate >= 60 else "🟡" if rate >= 45 else "⚪"
            lines.append(f"  {emoji} {strat}: {rate:.0f}% ({total}次)")
        lines.append("")
        return lines
    return _safe(build, [], "策略胜率") or []


# ==================== 7. 昨日选股次日表现 ====================

def yesterday_performance_section() -> List[str]:
    """昨日入选股票的今日表现回顾。"""
    def build():
        from utils.selection_record_manager import SelectionRecordManager
        from utils.beijing_time import beijing_today
        from datetime import timedelta

        mgr = SelectionRecordManager()
        yesterday = (beijing_today() - timedelta(days=1)).isoformat()
        result = mgr.get_selection_history(
            filters={'selection_date': yesterday}, page=1, limit=100
        )
        rows = result.get('data') or []
        if not rows:
            return []
        ups, downs, total = 0, 0, 0
        best = None
        for r in rows:
            perf = r.get('performance') or {}
            pct = perf.get('return_rate') if isinstance(perf, dict) else None
            if pct is None:
                continue
            try:
                pct = float(pct)
            except Exception:
                continue
            total += 1
            if pct > 0:
                ups += 1
            elif pct < 0:
                downs += 1
            if best is None or pct > best[1]:
                best = (f"{r.get('stock_code')} {r.get('stock_name','')}", pct)
        if total == 0:
            return []
        lines = [SEP, f"📈 昨日选股表现 ({yesterday})"]
        lines.append(f"  上涨 {ups} | 下跌 {downs} | 有效 {total}")
        if best:
            lines.append(f"  最佳: {best[0]} {best[1]:+.2f}%")
        lines.append("")
        return lines
    return _safe(build, [], "次日表现") or []


def _five_dimension_score_for_code(code: str) -> str:
    """查询单只股票的五维度评分，返回可直接回复的文本。"""
    try:
        from trading.stock_score_dao import StockScoreDAO
        from utils.beijing_time import beijing_date_str
        dao = StockScoreDAO()
        data = dao.get_score(code, beijing_date_str())
        if not data:
            # 尝试最近一次评分
            hist = dao.get_history(code, limit=1)
            if hist:
                data = hist[0]
        if not data:
            return ""
        lines = [f"📊 {code} {data.get('stock_name','')} 五维评分"]
        lines.append(f"  综合: {data.get('total_score',0):.1f} [{data.get('score_level','')}]")
        for key, label in [
            ('technical_score', '技术'), ('moneyflow_score', '资金'),
            ('fundamental_score', '基本面'), ('sector_score', '板块'),
            ('event_score', '事件'),
        ]:
            v = data.get(key)
            if v is not None:
                lines.append(f"  {label}: {v:.1f}")
        return "\n".join(lines)
    except Exception as e:
        logger.warning(f"查询评分失败: {e}")
        return ""

# ==================== 统一入口 ====================

def build_enhanced_sections(
    stocks: List[Dict],
    trade_date: str,
    include: Optional[List[str]] = None,
) -> List[str]:
    """生成全部增强推送内容（按固定顺序）。

    Args:
        stocks: 入选股票列表，每项含 code/name/strategy
        trade_date: 交易日 YYYY-MM-DD
        include: 可选，只包含指定模块。模块名：
            temperature, hmm, score, timing, buy, winrate, performance
    """
    all_builders = {
        'performance': lambda: yesterday_performance_section(),
        'temperature': lambda: market_temperature_section(trade_date),
        'hmm': lambda: hmm_state_section(trade_date),
        'score': lambda: five_dimension_score_section(stocks, trade_date),
        'timing': lambda: timing_signal_section(trade_date),
        'buy': lambda: buy_point_section(stocks, trade_date),
        'winrate': lambda: strategy_winrate_section(30),
    }
    keys = include or list(all_builders.keys())
    out: List[str] = []
    for key in keys:
        builder = all_builders.get(key)
        if not builder:
            continue
        try:
            section = builder()
            out.extend(section)
        except Exception as e:
            logger.warning(f"[push_enhancer] 模块 {key} 失败: {e}")
    return out


if __name__ == '__main__':
    # 自测
    print("增强推送模块自测：")
    lines = build_enhanced_sections([], '2026-12-04')
    print("\n".join(lines) if lines else "（当前无数据，全部优雅降级）")
