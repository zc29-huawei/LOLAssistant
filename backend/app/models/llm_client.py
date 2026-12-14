from __future__ import annotations

import logging
import time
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
            logger.error("[LLM] 调用中止：尚未在 .env 中配置有效的 LLM_API_KEY")
            raise RuntimeError(
                "尚未配置有效的 LLM_API_KEY，请在项目根目录 .env 中填写云端大模型 API Key。"
            )
        client = self._get_client()
        t0 = time.perf_counter()
        logger.info(
            "[LLM] 开始调用云端大模型 | model=%s | base_url=%s | prompt_chars=%d",
            self.settings.llm_model,
            self.settings.llm_base_url,
            len(system_prompt) + len(user_prompt),
        )
        try:
            response = client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=temperature,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except Exception:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            logger.exception(
                "[LLM] 云端大模型调用失败 | model=%s | base_url=%s | elapsed=%dms",
                self.settings.llm_model,
                self.settings.llm_base_url,
                elapsed_ms,
            )
            raise
        content = response.choices[0].message.content if response.choices else ""
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[LLM] 云端大模型返回成功 | model=%s | output_chars=%d | elapsed=%dms",
            self.settings.llm_model,
            len(content or ""),
            elapsed_ms,
        )
        return (content or "").strip()
