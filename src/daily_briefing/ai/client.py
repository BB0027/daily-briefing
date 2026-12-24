from __future__ import annotations

import json
import re
from typing import Any

import httpx

from ..config import AIConfig


def _extract_json_object(text: str) -> dict[str, Any]:
    """Parse JSON object from raw model text, stripping markdown code fences if present."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.S | re.I)
    if fence:
        cleaned = fence.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("LLM response JSON root must be an object")
    return data


class OpenAICompatClient:
    """Minimal, dependency-light OpenAI-compatible chat client for single-step workflows."""

    def __init__(self, config: AIConfig) -> None:
        self.config = config

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def chat_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 1200,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("AI client is not configured (AI_API_KEY missing)")

        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.config.reasoning_effort:
            payload["reasoning_effort"] = self.config.reasoning_effort

        with httpx.Client(timeout=self.config.timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 400 and (
                "response_format" in resp.text or "reasoning_effort" in resp.text
            ):
                # Some compatible endpoints reject optional parameters; retry cleanly without them
                if "response_format" in resp.text:
                    payload.pop("response_format", None)
                if "reasoning_effort" in resp.text:
                    payload.pop("reasoning_effort", None)
                resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()

        content = body["choices"][0]["message"]["content"]
        return _extract_json_object(content)
