"""通用 RSS 采集器：feedparser 解析任意 RSS/Atom 信源。"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import List
from urllib.parse import urlparse

import feedparser
import requests

from app.collectors.base import BaseCollector
from app.models.event import SecurityEvent
from app.utils.http import get_with_retry
from app.utils.logging import get_logger

logger = get_logger("rss")


def _strip_html(raw: str) -> str:
    """去掉 HTML 标签，压缩空白，得到纯文本。"""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


class RSSCollector(BaseCollector):
    """按 `URL|领域` 配置实例化，一份 feed 一个采集器。"""

    def __init__(self, feed_url: str, category: str = "geopolitical", limit: int = 15,
                 user_agent: str = "", timeout: int = 20) -> None:
        self.feed_url = feed_url
        self.category = category
        self.limit = limit
        self.user_agent = user_agent
        self.timeout = timeout
        host = (urlparse(feed_url).hostname or "feed").removeprefix("www.")
        self.name = f"rss:{host}"

    def collect(self) -> List[SecurityEvent]:
        if urlparse(self.feed_url).scheme.lower() != "https":
            logger.warning("RSS 跳过非 HTTPS 信源：%s", self.name)
            return []
        headers = {"User-Agent": self.user_agent} if self.user_agent else {}
        try:
            resp = get_with_retry(self.feed_url, timeout=self.timeout, headers=headers)
            if any(urlparse(item.url).scheme.lower() != "https" for item in (*resp.history, resp)):
                logger.warning("RSS 跳过经非 HTTPS 重定向的信源：%s", self.name)
                return []
            content = resp.content
        except Exception as exc:
            logger.warning("RSS 抓取失败 %s：%s", self.name, type(exc).__name__)
            return []
        feed = feedparser.parse(content)
        if feed.get("bozo") and not feed.entries:
            logger.warning("RSS 解析异常 %s：%s", self.name, feed.get("bozo_exception"))
        events: List[SecurityEvent] = []
        for entry in feed.entries[: self.limit]:
            title = (entry.get("title") or "").strip()
            link = entry.get("link") or ""
            if not title:
                continue
            # 优先取完整正文 content，其次 summary，再去 HTML 得到纯文本
            summary = entry.get("summary") or ""
            content_full = ""
            content_list = entry.get("content") or []
            if content_list:
                content_full = content_list[0].get("value") or ""
            raw_body = _strip_html(content_full) or _strip_html(summary)
            published = None
            for key in ("published_parsed", "updated_parsed"):
                parsed = entry.get(key)
                if parsed:
                    try:
                        published = datetime(*parsed[:6], tzinfo=timezone.utc)
                    except (TypeError, ValueError):
                        published = None
                    break
            # Google 新闻等聚合源会带上原始媒体名（如 SecurityWeek），用于展示
            origin = ""
            source_info = entry.get("source")
            if source_info is not None:
                origin = (source_info.get("title") or "").strip()
            # 标题末尾常带「 - 媒体名」，去掉避免重复
            if origin and title.endswith(f" - {origin}"):
                title = title[: -len(f" - {origin}")].strip()

            events.append(
                SecurityEvent(
                    title=title,
                    source=self.name,
                    origin=origin,
                    url=link,
                    category=self.category,
                    raw=f"{title}. {raw_body}" if raw_body else title,
                    event_id=link or title,
                    published_at=published,
                )
            )
        return events
