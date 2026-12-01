"""带指数退避重试的 HTTP GET。

采集普遍依赖境外/第三方站点，网络抖动或代理不稳时单次请求易失败。
这里统一做重试，降低「一次抖动丢整源」的概率。4xx 客户端错误（429 除外）
不重试，避免对明确的拒绝浪费等待。
"""
from __future__ import annotations

import time
from typing import Optional

import requests

from app.utils.logging import get_logger

logger = get_logger("http")

# 这些状态码重试无意义：客户端错误（4xx）直接放弃；
# 503 常见于聚合源（如 Google News）对代理出口 IP 的持续性反爬/限流，
# 重试往往仍是 503，反而让每个源多耗十几秒，因此也直接跳过。
# 429（限流）保留重试，退避后通常能恢复。
_NO_RETRY_STATUS = {400, 401, 403, 404, 405, 410, 503}


def get_with_retry(
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: int = 20,
    retries: int = 2,
    backoff: float = 1.5,
    **kwargs,
) -> requests.Response:
    """GET 请求，网络错误/超时/5xx/429 按指数退避重试。

    retries=2 表示最多额外重试 2 次（共 3 次尝试），间隔 backoff*(n+1) 秒。
    """
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout, **kwargs)
            resp.raise_for_status()
            return resp
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in _NO_RETRY_STATUS:
                raise
            last_exc = exc
        except Exception as exc:  # 网络错误、超时、连接重置等
            last_exc = exc
        if attempt < retries:
            time.sleep(backoff * (attempt + 1))
    assert last_exc is not None
    raise last_exc
