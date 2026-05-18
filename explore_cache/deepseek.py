from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib import error, request


@dataclass
class DeepSeekUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    prompt_cache_hit_tokens: int | None = None
    prompt_cache_miss_tokens: int | None = None


@dataclass
class DeepSeekResult:
    content: str
    usage: DeepSeekUsage
    model: str


class DeepSeekClient:
    def __init__(self, api_key: str, base_url: str = "https://api.deepseek.com", timeout: float = 30.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def chat_completions(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 64,
        temperature: float = 0.0,
        thinking: str = "disabled",
    ) -> DeepSeekResult:
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "thinking": {"type": thinking},
        }
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
            raise RuntimeError(f"DeepSeek request failed: {exc.code} {detail}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"DeepSeek request failed: {exc.reason}") from exc

        parsed = json.loads(raw)
        usage = parsed.get("usage") or {}
        choice = (parsed.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        return DeepSeekResult(
            content=message.get("content", ""),
            model=parsed.get("model", model),
            usage=DeepSeekUsage(
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
                total_tokens=int(usage.get("total_tokens", 0)),
                prompt_cache_hit_tokens=usage.get("prompt_cache_hit_tokens"),
                prompt_cache_miss_tokens=usage.get("prompt_cache_miss_tokens"),
            ),
        )

