"""LLM 调用共享工具：指数退避重试 + 统一 API 调用。

解决 translator/analyzer/wechat_rewriter 三个 agent 各自 copy-paste
相同 HTTP 调用逻辑的问题。
"""

import time
import random
import logging
import requests


# 可重试的错误：限流、服务端错误、网络错误
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


def _is_retryable(exception: Exception | None, status_code: int | None) -> bool:
    if status_code is not None and status_code in _RETRYABLE_STATUSES:
        return True
    if isinstance(exception, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
        return True
    return False


def call_llm(
    messages: list[dict],
    config: dict,
    logger: logging.Logger | None = None,
) -> str:
    """调用 OpenAI 兼容 API，内置指数退避重试。

    Args:
        messages: [{"role": "...", "content": "..."}] 格式的消息列表
        config: agent 的完整 config 字典（含 config.api_key/base_url/model 等）
        logger: 可选的 logger，不传则用 print

    Returns:
        LLM 响应文本

    Raises:
        RuntimeError: 所有重试均失败后抛出
    """
    log = logger or logging.getLogger("llm_utils")

    cfg = config.get("config", {})
    api_key = cfg.get("api_key", "")
    base_url = cfg.get("base_url", "").rstrip("/")
    model = cfg.get("model", "")
    max_tokens = cfg.get("max_tokens", 2000)
    temperature = cfg.get("temperature", 0.3)
    timeout = cfg.get("timeout", 60)
    max_attempts = cfg.get("retry_attempts", 3)

    if not api_key:
        raise ValueError("未设置 API Key")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }

    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=timeout,
            )

            if response.status_code == 200:
                return response.json()["choices"][0]["message"]["content"].strip()

            error_detail = response.text[:200]
            log.warning("LLM 调用失败 (HTTP %s, 第 %s/%s 次): %s",
                       response.status_code, attempt, max_attempts, error_detail)

            if not _is_retryable(None, response.status_code):
                raise RuntimeError(
                    f"不可重试的错误 (HTTP {response.status_code}): {error_detail}"
                )

            last_error = RuntimeError(f"HTTP {response.status_code}: {error_detail}")

        except requests.exceptions.Timeout as e:
            log.warning("LLM 调用超时 (第 %s/%s 次)", attempt, max_attempts)
            last_error = e

        except requests.exceptions.ConnectionError as e:
            log.warning("LLM 调用连接错误 (第 %s/%s 次): %s", attempt, max_attempts, e)
            last_error = e

        except RuntimeError:
            raise

        if attempt < max_attempts:
            backoff = (2 ** (attempt - 1)) + random.uniform(0, 1)
            log.info("等待 %.1f 秒后重试...", backoff)
            time.sleep(backoff)

    raise RuntimeError(f"LLM 调用失败，已重试 {max_attempts} 次") from last_error
