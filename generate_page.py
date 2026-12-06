# -*- coding: utf-8 -*-
"""
GitHub Pages 静态网页生成器

由 GitHub Actions 每天收盘后调用，读取选股数据库和增强分析结果，
生成一个自包含的静态 index.html（数据内嵌，无需后端），提交到仓库根目录，
通过 GitHub Pages 发布。访客访问 https://<用户名>.github.io/<仓库名>/ 即可查看。

输出：仓库根目录 index.html
"""
import json
import logging
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Any

from utils.beijing_time import beijing_now, beijing_date_str, beijing_time_str

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


# ==================== 数据收集 ====================

def _safe(func, default, label=""):
    try:
        return func()
    except Exception as e:
        logger.warning(f"[generate_page] {label or getattr(func,'__name__','?')} 降级: {e}")
        return default


def collect_selection(date_str: str) -> Dict[str, Any]:
    """收集当日选股结果。"""
    def build():
        from utils.selection_record_manager import SelectionRecordManager
        mgr = SelectionRecordManager()
        result = mgr.get_selection_history(
            filters={'selection_date': date_str}, page=1, limit=500
        )
        rows = result.get('data') or []
        # 按策略分组
        by_strategy: Dict[str, List] = {}
        for r in rows:
            strat = r.get('strategy_name', '未知')
            by_strategy.setdefault(strat, []).append({
                'code': r.get('stock_code', ''),
                'name': r.get('stock_name', ''),
                'price': r.get('selection_price'),
                'score': r.get('score'),
            })
        # 全部股票（去重）
        stocks = []
        seen = set()
        for r in rows:
            code = r.get('stock_code', '')
            if code in seen:
                continue
            seen.add(code)
            stocks.append({
                'code': code,
                'name': r.get('stock_name', ''),
                'price': r.get('selection_price'),
                'strategy': r.get('strategy_name', ''),
            })
        return {'total': len(stocks), 'by_strategy': by_strategy, 'stocks': stocks}
    return _safe(build, {'total': 0, 'by_strategy': {}, 'stocks': []}, '选股结果')


def collect_market() -> Dict[str, Any]:
    """收集大盘指数和板块数据（实时接口）。"""
    result: Dict[str, Any] = {'indices': [], 'sectors': '', 'news': []}

    # 指数
    def indices():
        import requests
        codes = [('sh000001', '上证指数'), ('sz399001', '深证成指'),
                 ('sz399006', '创业板指'), ('sh000688', '科创50')]
        out = []
        for code, name in codes:
            try:
                resp = requests.get(f'https://qt.gtimg.cn/q={code}', timeout=5,
                                    headers={'User-Agent': 'Mozilla/5.0'})
                parts = resp.text.split('~')
                if len(parts) > 32:
                    pct = parts[32]
                    out.append({
                        'name': name, 'price': parts[3], 'pct': pct,
                        'up': float(pct) > 0 if pct else False,
                        'down': float(pct) < 0 if pct else False,
                    })
            except Exception:
                continue
        return out
    result['indices'] = _safe(indices, [], '指数行情')

    # 板块
    def sectors():
        from sector_data import format_sector_message
        return format_sector_message() or ''
    result['sectors'] = _safe(sectors, '', '板块数据')

    # 新闻
    def news():
        import requests
        resp = requests.get(
            'https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=8&page=1',
            timeout=8, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn'})
        data = resp.json().get('result', {}).get('data', [])
        return [{'title': d.get('title', ''), 'intro': d.get('intro', '')} for d in data[:8]]
    result['news'] = _safe(news, [], '财经新闻')

    return result


def collect_enhanced(date_str: str) -> Dict[str, Any]:
    """收集增强分析：温度、HMM、胜率、次日表现、数据源健康。"""
    out: Dict[str, Any] = {}

    def temperature():
        from trading.market_temperature_dao import MarketTemperatureDAO
        dao = MarketTemperatureDAO()
        d = dao.query_by_date(date_str) or dao.get_latest()
        if not d:
            return None
        return {
            'temperature': d.get('temperature'), 'status': d.get('status'),
            'position_ratio': d.get('position_ratio'), 'action': d.get('action'),
        }
    out['temperature'] = _safe(temperature, None, '市场温度')

    def winrate():
        from utils.push_enhancer import strategy_winrate_section
        return strategy_winrate_section(30)
    out['winrate'] = _safe(winrate, [], '策略胜率')

    def performance():
        from utils.push_enhancer import yesterday_performance_section
        return yesterday_performance_section()
    out['performance'] = _safe(performance, [], '次日表现')

    def health():
        from utils.data_source_health import check_all_sources
        return check_all_sources()
    out['health'] = _safe(health, [], '数据源健康')

    return out


def collect_push_history() -> Dict[str, Any]:
    """收集推送历史记录。"""
    def stats():
        from utils.push_record_manager import get_push_record_manager
        return get_push_record_manager().get_stats()
    def daily():
        from utils.push_record_manager import get_push_record_manager
        return get_push_record_manager().get_daily_summary(30)
    def records():
        from utils.push_record_manager import get_push_record_manager
        return get_push_record_manager().get_records(page=1, per_page=30)
    return {
        'stats': _safe(stats, {}, '推送统计'),
        'daily': _safe(daily, [], '每日汇总'),
        'records': _safe(records, {'data': []}, '推送明细').get('data', []),
    }


# ==================== HTML 生成 ====================

def esc(s) -> str:
    import html
    return html.escape(str(s)) if s is not None else ''


def render_indices(indices: List[Dict]) -> str:
    if not indices:
        return '<p class="empty">暂无行情数据</p>'
    cards = []
    for idx in indices:
        cls = 'up' if idx['up'] else ('down' if idx['down'] else 'flat')
        arrow = '▲' if idx['up'] else ('▼' if idx['down'] else '—')
        cards.append(f'''
        <div class="index-card {cls}">
            <div class="index-name">{esc(idx['name'])}</div>
            <div class="index-price">{esc(idx['price'])}</div>
            <div class="index-pct">{arrow} {esc(idx['pct'])}%</div>
        </div>''')
    return '<div class="index-grid">' + ''.join(cards) + '</div>'


def render_stocks(stocks: List[Dict]) -> str:
    if not stocks:
        return '<p class="empty">当日暂无选股结果（非交易日或数据生成中）</p>'
    rows = []
    for s in stocks:
        price = s.get('price')
        price_str = f"{float(price):.2f}" if price else '-'
        rows.append(f'''<tr>
            <td class="code">{esc(s['code'])}</td>
            <td>{esc(s['name'])}</td>
            <td class="price">¥{price_str}</td>
            <td><span class="strategy-tag">{esc(s['strategy'])}</span></td>
        </tr>''')
    return f'''
    <div class="table-wrap"><table class="data-table">
        <thead><tr><th>代码</th><th>名称</th><th>价格</th><th>命中策略</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
    </table></div>'''


def render_lines(lines: List[str]) -> str:
    if not lines:
        return '<p class="empty">暂无数据</p>'
    out = []
    for l in lines:
        if l.startswith('━'):
            out.append('<hr>')
        else:
            out.append(f'<div class="line">{esc(l)}</div>')
    return ''.join(out)


def render_health(health: List[Dict]) -> str:
    if not health:
        return '<p class="empty">暂无数据</p>'
    items = []
    for h in health:
        ok = h.get('status') == 'ok'
        dot = '🟢' if ok else '🔴'
        items.append(f'''<div class="health-item">
            <span>{dot}</span><span class="hname">{esc(h['name'])}</span>
            <span class="hlatency">{h.get('latency_ms','-')}ms</span>
        </div>''')
    return ''.join(items)


def render_news(news: List[Dict]) -> str:
    if not news:
        return '<p class="empty">暂无新闻</p>'
    return ''.join(f'''<div class="news-item">
        <div class="news-title">{esc(n['title'])}</div>
        {f'<div class="news-intro">{esc(n["intro"])}</div>' if n.get('intro') else ''}
    </div>''' for n in news)


def render_daily_history(daily: List[Dict]) -> str:
    if not daily:
        return '<p class="empty">暂无推送记录</p>'
    rows = []
    for d in daily:
        rows.append(f'''<tr>
            <td>{esc(d['push_date'])}</td>
            <td>{d.get('selection_count',0)}</td>
            <td>{d.get('morning_count',0)}</td>
            <td>{d.get('evening_count',0)}</td>
            <td>{d.get('total_stocks',0)}</td>
            <td class="up">{d.get('success_count',0)}</td>
            <td class="down">{d.get('failed_count',0)}</td>
        </tr>''')
    return f'''<div class="table-wrap"><table class="data-table">
        <thead><tr><th>日期</th><th>选股</th><th>早间</th><th>晚间</th><th>入选股</th><th>成功</th><th>失败</th></tr></thead>
        <tbody>{''.join(rows)}</tbody></table></div>'''


def build_html(data: Dict[str, Any]) -> str:
    sel = data['selection']
    market = data['market']
    enhanced = data['enhanced']
    history = data['history']
    gen_time = data['generated_at']
    trade_date = data['trade_date']

    temp = enhanced.get('temperature') or {}
    temp_html = ''
    if temp:
        t = temp.get('temperature')
        ratio = temp.get('position_ratio')
        try:
            ratio_str = f"{float(ratio)*100:.0f}%" if ratio is not None else '-'
        except Exception:
            ratio_str = str(ratio)
        temp_html = f'''
        <div class="temp-box">
            <div class="temp-value">{esc(t)}<span class="temp-unit">°</span></div>
            <div class="temp-meta">
                <div><strong>{esc(temp.get('status','-'))}</strong></div>
                <div>建议仓位: {ratio_str}</div>
                <div class="temp-action">{esc(temp.get('action',''))}</div>
            </div>
        </div>'''

    stats = history.get('stats') or {}

    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>缅A每日推送 · 量化选股看板</title>
<style>
:root{{--up:#e74c3c;--down:#10b981;--primary:#6366f1;--bg:#f1f5f9;--card:#fff;--text:#1e293b;--muted:#64748b;--border:#e2e8f0}}
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;background:var(--bg);color:var(--text);line-height:1.6}}
.wrap{{max-width:1200px;margin:0 auto;padding:20px}}
header{{background:linear-gradient(135deg,#4f46e5,#ec4899);color:#fff;border-radius:16px;padding:28px 32px;margin-bottom:24px;box-shadow:0 8px 24px rgba(79,70,229,.25)}}
header h1{{font-size:28px;margin-bottom:6px}}
header .sub{{opacity:.9;font-size:14px}}
header .meta{{margin-top:14px;font-size:12px;opacity:.8}}
.section{{background:var(--card);border-radius:14px;padding:22px 24px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,.05)}}
.section h2{{font-size:18px;margin-bottom:16px;padding-bottom:10px;border-bottom:2px solid var(--primary);color:#4338ca}}
.index-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px}}
.index-card{{border-radius:12px;padding:16px;border:1px solid var(--border);background:#fafafa}}
.index-card.up{{background:#fef2f2;border-color:#fecaca}}
.index-card.down{{background:#f0fdf4;border-color:#bbf7d0}}
.index-name{{font-size:13px;color:var(--muted)}}
.index-price{{font-size:22px;font-weight:700;margin:4px 0}}
.index-pct{{font-size:14px;font-weight:600}}
.index-card.up .index-pct{{color:var(--up)}}
.index-card.down .index-pct{{color:var(--down)}}
.index-card.flat .index-pct{{color:var(--muted)}}
.stat-row{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:8px}}
.stat-box{{background:#f8fafc;border-radius:10px;padding:14px;text-align:center}}
.stat-box .n{{font-size:26px;font-weight:700;color:var(--primary)}}
.stat-box .l{{font-size:12px;color:var(--muted)}}
.table-wrap{{overflow-x:auto}}
.data-table{{width:100%;border-collapse:collapse;font-size:14px}}
.data-table th{{background:#f1f5f9;padding:10px;text-align:left;font-size:12px;color:var(--muted)}}
.data-table td{{padding:9px 10px;border-bottom:1px solid #f1f5f9}}
.data-table tr:hover{{background:#f8fafc}}
.code{{font-family:monospace;color:var(--muted)}}
.price{{color:var(--up);font-weight:600}}
.strategy-tag{{display:inline-block;background:#eef2ff;color:#4338ca;padding:2px 8px;border-radius:5px;font-size:12px}}
.up{{color:var(--up);font-weight:600}}
.down{{color:var(--down);font-weight:600}}
.temp-box{{display:flex;align-items:center;gap:24px;background:linear-gradient(135deg,#fff7ed,#fef2f2);border-radius:12px;padding:18px 24px}}
.temp-value{{font-size:52px;font-weight:800;color:var(--up);line-height:1}}
.temp-unit{{font-size:24px}}
.temp-meta{{font-size:14px;line-height:1.8}}
.temp-action{{color:var(--muted);font-size:13px}}
.grid-2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:20px}}
.line{{font-size:13px;padding:2px 0;white-space:pre-wrap}}
hr{{border:none;border-top:1px dashed var(--border);margin:8px 0}}
.health-item{{display:flex;align-items:center;gap:10px;padding:6px 0;font-size:14px}}
.hname{{flex:1}}
.hlatency{{color:var(--muted);font-size:12px}}
.news-item{{padding:10px 0;border-bottom:1px solid #f1f5f9}}
.news-title{{font-size:14px;font-weight:600}}
.news-intro{{font-size:12px;color:var(--muted);margin-top:4px}}
.sector-text{{font-size:13px;white-space:pre-wrap;line-height:1.8}}
.empty{{color:var(--muted);font-size:13px;padding:16px 0;text-align:center}}
footer{{text-align:center;color:var(--muted);font-size:12px;padding:20px}}
@media(max-width:768px){{.wrap{{padding:12px}}header h1{{font-size:22px}}.grid-2{{grid-template-columns:1fr}}}}
</style>
</head>
<body>
<div class="wrap">
    <header>
        <h1>📈 缅A每日推送 · 量化选股看板</h1>
        <div class="sub">15种策略选股 · 大盘复盘 · 五维评分 · 市场温度 · 推送记录</div>
        <div class="meta">数据日期：{esc(trade_date)} ｜ 生成时间：{esc(gen_time)}（北京时间）</div>
    </header>

    <div class="section">
        <h2>📊 今日大盘复盘</h2>
        {render_indices(market['indices'])}
    </div>

    <div class="section">
        <h2>🎯 今日选股结果 <span style="font-size:14px;color:var(--muted)">共 {sel['total']} 只</span></h2>
        {render_stocks(sel['stocks'])}
    </div>

    <div class="section">
        <h2>🌡️ 市场温度与增强分析</h2>
        {temp_html if temp_html else '<p class="empty">暂无市场温度数据</p>'}
        <div class="grid-2" style="margin-top:18px">
            <div>
                <h3 style="font-size:14px;color:var(--muted);margin-bottom:8px">策略近30天胜率</h3>
                {render_lines(enhanced.get('winrate', []))}
            </div>
            <div>
                <h3 style="font-size:14px;color:var(--muted);margin-bottom:8px">昨日选股表现</h3>
                {render_lines(enhanced.get('performance', []))}
            </div>
        </div>
        <div style="margin-top:18px">
            <h3 style="font-size:14px;color:var(--muted);margin-bottom:8px">数据源健康</h3>
            {render_health(enhanced.get('health', []))}
        </div>
    </div>

    <div class="grid-2">
        <div class="section">
            <h2>📈 板块分析</h2>
            <div class="sector-text">{esc(market['sectors']) if market['sectors'] else '<p class="empty">暂无板块数据</p>'}</div>
        </div>
        <div class="section">
            <h2>📰 财经要闻</h2>
            {render_news(market['news'])}
        </div>
    </div>

    <div class="section">
        <h2>📮 推送历史记录</h2>
        <div class="stat-row">
            <div class="stat-box"><div class="n">{esc(stats.get('total',0))}</div><div class="l">总推送</div></div>
            <div class="stat-box"><div class="n up">{esc(stats.get('success',0))}</div><div class="l">成功</div></div>
            <div class="stat-box"><div class="n down">{esc(stats.get('failed',0))}</div><div class="l">失败</div></div>
            <div class="stat-box"><div class="n">{esc(stats.get('success_rate',0))}%</div><div class="l">成功率</div></div>
        </div>
        <div style="margin-top:16px">
            <h3 style="font-size:14px;color:var(--muted);margin-bottom:8px">每日汇总（近30天）</h3>
            {render_daily_history(history.get('daily', []))}
        </div>
    </div>

    <footer>
        本页面由 GitHub Actions 每日自动生成 · 数据仅供学习研究，不构成投资建议<br>
        股市有风险，投资需谨慎 · © 缅A每日推送
    </footer>
</div>
</body>
</html>'''


def main():
    date_str = beijing_date_str()
    logger.info(f"开始生成静态页面，日期: {date_str}")

    data = {
        'trade_date': date_str,
        'generated_at': beijing_time_str(),
        'selection': collect_selection(date_str),
        'market': collect_market(),
        'enhanced': collect_enhanced(date_str),
        'history': collect_push_history(),
    }

    html = build_html(data)
    out = Path('index.html')
    out.write_text(html, encoding='utf-8')
    logger.info(f"✅ 静态页面已生成: {out} ({out.stat().st_size} bytes)")


if __name__ == '__main__':
    main()
