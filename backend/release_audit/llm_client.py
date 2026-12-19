"""纯 urllib.request 实现的 OpenAI 兼容 LLM 客户端（支持 DeepSeek / Qwen / OpenAI）"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from backend.core.correlation import correlation_headers


class LLMClientError(RuntimeError):
    """LLM 调用异常"""


class OpenAICompatibleClient:
    """零依赖调用任何 OpenAI 格式的 Chat Completions 接口（支持 Function Calling）"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.1,
        timeout: int = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.temperature = temperature
        self.timeout = timeout

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise LLMClientError("未配置 API Key，请在系统设置中填写或切换为本地模拟模式。")

        url = f"{self.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url=url,
            data=data,
            method="POST",
            headers=correlation_headers({
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }),
        )
        try:
            # The operator-configured LLM endpoint is validated as HTTPS in settings.
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # nosec B310
                body = resp.read().decode("utf-8")
                parsed = json.loads(body)
                return parsed["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            raise LLMClientError(f"HTTP {e.code}: {err_body[:300]}") from e
        except urllib.error.URLError as e:
            raise LLMClientError(f"网络请求失败: {e.reason}") from e
        except Exception as e:
            raise LLMClientError(f"解析 LLM 响应失败: {e}") from e
