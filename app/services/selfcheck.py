"""运行后自检：条数不足或摘要退回英文时，通过 Server酱推送告警到微信。

无人值守运行时，若因 LLM 余额不足 / 网络故障导致「条数不足」或
「摘要退回英文模板」，第一时间告警，避免打开日报才发现异常。
"""
from __future__ import annotations

import re
from typing import List

import requests

from app.utils.logging import get_logger

logger = get_logger("selfcheck")

_CJK_RE = re.compile(r"[一-鿿]")

# 单条摘要中文占比低于此值视为「未翻译 / 英文模板」
_CN_MIN_RATIO = 0.3
# Server酱 Turbo 版推送接口
_SERVERCHAN_URL = "https://sctapi.ftqq.com/{key}.send"
# DeepSeek 余额查询接口与低余额告警阈值（元）
_BALANCE_URL = "https://api.deepseek.com/user/balance"
BALANCE_WARN_THRESHOLD = 3.0


def _chinese_ratio(text: str) -> float:
    """摘要中中文字符占非空白字符的比例。"""
    if not text:
        return 0.0
    stripped = re.sub(r"\s", "", text)
    if not stripped:
        return 0.0
    return len(_CJK_RE.findall(stripped)) / len(stripped)


def diagnose(events, min_items: int) -> List[str]:
    """返回自检发现的问题列表；空列表表示正常。"""
    problems: List[str] = []
    count = len(events)

    if count < min_items:
        problems.append(f"条数不足：仅 {count} 条，目标 ≥ {min_items} 条")

    if events:
        english = sum(1 for e in events if _chinese_ratio(e.summary or "") < _CN_MIN_RATIO)
        # 过半条目中文占比过低，通常意味着 LLM 摘要失败、退回了英文模板
        if english * 2 >= count:
            problems.append(
                f"英文摘要偏多：{english}/{count} 条中文占比过低（可能 LLM 摘要失败、回退模板）"
            )
    return problems


def _send_serverchan(key: str, title: str, desp: str, timeout: int = 15) -> bool:
    if not key:
        return False
    try:
        session = requests.Session()
        session.trust_env = False  # 直连，不继承全局代理（避免代理抖动影响告警）
        resp = session.post(
            _SERVERCHAN_URL.format(key=key),
            data={"title": title[:32], "desp": desp},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json() if resp.content else {}
        ok = isinstance(data, dict) and data.get("code") == 0
        if not ok:
            logger.warning("Server酱返回异常：%s", str(data)[:200])
        return ok
    except Exception as exc:
        logger.warning("Server酱告警发送失败：%s", type(exc).__name__)
        return False


def _cfg_str(config, name: str) -> str:
    """安全读取字符串配置：非字符串（如测试中的 Mock）一律视为空。"""
    value = getattr(config, name, "")
    return value.strip() if isinstance(value, str) else ""


def check_llm_balance(config, threshold: float = BALANCE_WARN_THRESHOLD):
    """查询 DeepSeek CNY 余额；非 DeepSeek 端点或查询失败返回 None。"""
    key = _cfg_str(config, "llm_api_key")
    base = _cfg_str(config, "llm_api_base")
    if not key or "api.deepseek.com" not in base:
        return None
    try:
        session = requests.Session()
        session.trust_env = False  # 直连，不继承全局代理
        resp = session.get(
            _BALANCE_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("查询 LLM 余额失败：%s", type(exc).__name__)
        return None
    for info in data.get("balance_infos", []) or []:
        if info.get("currency") == "CNY":
            try:
                return float(info.get("total_balance", "0"))
            except (TypeError, ValueError):
                return None
    return None


def run(events, min_items: int, config, date_str: str) -> List[str]:
    """执行自检；发现问题则通过 Server酱推送。返回问题列表（空=正常）。"""
    problems = diagnose(events, min_items)

    # 余额检查：避免 DeepSeek 余额耗尽后摘要退回英文而无人察觉
    balance = check_llm_balance(config)
    if balance is not None:
        logger.info("LLM 余额：%.2f 元", balance)
        if balance < BALANCE_WARN_THRESHOLD:
            problems.append(
                f"DeepSeek 余额偏低：{balance:.2f} 元（低于 {BALANCE_WARN_THRESHOLD:.0f} 元），建议尽快充值"
            )

    if not problems:
        logger.info("自检通过：共 %d 条，摘要语言正常", len(events))
        return []

    title = f"⚠️ 安防日报自检异常 {date_str}"
    desp = (
        "## 发现问题\n"
        + "\n".join(f"- {p}" for p in problems)
        + "\n\n## 概况\n"
        + f"- 日期：{date_str}\n"
        + f"- 生成条数：{len(events)}\n"
        + f"- 目标条数：≥ {min_items}\n"
    )
    key = _cfg_str(config, "serverchan_key")
    if key:
        if _send_serverchan(key, title, desp):
            logger.info("自检告警已通过 Server酱推送到微信")
        else:
            logger.warning("自检告警推送失败（Server酱）")
    else:
        logger.info("未配置 SERVERCHAN_KEY，跳过微信告警")
    return problems
