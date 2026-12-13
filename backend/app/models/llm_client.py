from __future__ import annotations

import logging
from typing import Protocol

from openai import OpenAI

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMClientProtocol(Protocol):
    def is_configured(self) -> bool: ...
    def chat(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str: ...


class LLMClient:
    """OpenAI-compatible cloud LLM client (DeepSeek / Qwen / SiliconFlow / OpenAI / Gemini OpenAI endpoint)."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._client: OpenAI | None = None

    def is_configured(self) -> bool:
        key = (self.settings.llm_api_key or "").strip()
        return bool(key and key != "your_api_key_here")

    def _get_client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(
                api_key=self.settings.llm_api_key,
                base_url=self.settings.llm_base_url,
                timeout=60.0,
            )
        return self._client

    def chat(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        if not self.is_configured():
            raise RuntimeError(
                "尚未配置有效的 LLM_API_KEY，请在项目根目录 .env 中填写云端大模型 API Key。"
            )
        client = self._get_client()
        response = client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content if response.choices else ""
        return (content or "").strip()
