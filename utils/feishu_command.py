# -*- coding: utf-8 -*-
"""
飞书交互式查询（@机器人指令）

用法：
1. 在飞书开放平台创建「企业自建应用」，开通「机器人」能力
2. 配置事件订阅，把请求地址指向本服务的 /feishu/event
3. 在群里 @机器人 发送指令

支持的指令：
    /help              帮助
    /stock 000001      查个股五维评分
    /score 000001      同上
    /strategy          策略胜率排行
    /temperature       市场温度
    /health            数据源健康
    /watchlist         自选股信号
    /status            系统运行状态

说明：
- 本模块只负责「解析指令 → 生成回复文本」，不绑定具体 Web 框架
- Web 服务器通过 /feishu/event 路由接入
"""
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)

HELP_TEXT = """📖 缅A助手指令
/stock 代码  查个股五维评分（如 /stock 000001）
/score 代码   同上
/strategy     策略近30天胜率排行
/temperature  今日市场温度与仓位
/health       数据源健康检查
/watchlist    自选股买点信号
/status       系统运行状态
/help         显示本帮助"""


def handle_command(text: str) -> Tuple[bool, str]:
    """处理一条指令，返回 (是否识别, 回复文本)。"""
    text = (text or '').strip()
    if not text:
        return False, ''
    # 去掉 @机器人 的 mention 部分
    parts = text.split()
    cmd = parts[0].lower().strip('/@')
    arg = parts[1] if len(parts) > 1 else ''

    try:
        if cmd in ('help', '帮助', '?'):
            return True, HELP_TEXT

        if cmd in ('stock', 'score', '个股', '评分'):
            if not arg or not arg.isdigit():
                return True, "用法: /stock 000001（6位股票代码）"
            from utils.push_enhancer import _five_dimension_score_for_code
            reply = _five_dimension_score_for_code(arg)
            return True, reply or f"未查询到 {arg} 的评分数据"

        if cmd in ('strategy', '策略', '胜率'):
            from utils.push_enhancer import strategy_winrate_section
            lines = strategy_winrate_section(30)
            return True, "\n".join(lines) if lines else "暂无策略胜率数据"

        if cmd in ('temperature', '温度', '仓位'):
            from utils.beijing_time import beijing_date_str
            from utils.push_enhancer import market_temperature_section
            lines = market_temperature_section(beijing_date_str())
            return True, "\n".join(lines) if lines else "暂无市场温度数据"

        if cmd in ('health', '健康', '数据源'):
            from utils.data_source_health import check_all_sources
            results = check_all_sources()
            lines = ["🏥 数据源健康"]
            for r in results:
                flag = "✅" if r['status'] == 'ok' else "❌"
                lines.append(f"  {flag} {r['name']} {r['latency_ms']}ms")
            return True, "\n".join(lines)

        if cmd in ('watchlist', '自选'):
            from utils.watchlist_manager import get_watchlist_manager
            sigs = get_watchlist_manager().get_signals()
            if not sigs:
                return True, "自选股列表为空，请先在 Web 界面添加"
            lines = ["⭐ 自选股信号"]
            for s in sigs[:10]:
                flag = "✅可买" if s.get('can_buy') else "⏸等待"
                lines.append(f"  {s['code']} {s.get('name','')} 支撑{s.get('support','-')} {flag}")
            return True, "\n".join(lines)

        if cmd in ('status', '状态', '运行'):
            from utils.push_record_manager import get_push_record_manager
            from utils.beijing_time import beijing_time_str
            stats = get_push_record_manager().get_stats()
            return True, (
                f"🖥️ 系统运行正常\n"
                f"  当前北京时间: {beijing_time_str()}\n"
                f"  累计推送: {stats['total']} 次 (成功 {stats['success']})\n"
                f"  成功率: {stats['success_rate']}%\n"
                f"  最近推送: {stats['last_date'] or '-'}"
            )

        return False, ''
    except Exception as e:
        logger.warning(f"处理飞书指令失败: {e}")
        return True, f"❌ 查询失败: {e}"


def extract_command_from_event(event: dict) -> Optional[str]:
    """从飞书事件 payload 中提取用户发送的文本。"""
    try:
        msg = event.get('event', {}).get('message', {})
        content = msg.get('content', '')
        if not content:
            return None
        import json
        parsed = json.loads(content)
        text = parsed.get('text', '')
        # 去掉 @_user_1 等 mention 占位符
        import re
        text = re.sub(r'@_user_\d+\s*', '', text).strip()
        return text
    except Exception:
        return None
