from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Protocol

from openai import OpenAI

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMClientProtocol(Protocol):
    def is_configured(self) -> bool: ...
    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> str: ...
    def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> Iterator[str]: ...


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

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> str:
        use_model = model or self.settings.llm_model
        if not self.is_configured():
            logger.error("[LLM] 调用中止：尚未在 .env 中配置有效的 LLM_API_KEY")
            raise RuntimeError(
                "尚未配置有效的 LLM_API_KEY，请在项目根目录 .env 中填写云端大模型 API Key。"
            )
        client = self._get_client()
        t0 = time.perf_counter()
        logger.info(
            "[LLM] 开始调用云端大模型 | model=%s | base_url=%s | prompt_chars=%d | max_tokens=%s",
            use_model,
            self.settings.llm_base_url,
            len(system_prompt) + len(user_prompt),
            max_tokens,
        )
        kwargs: dict = {
            "model": use_model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        try:
            response = client.chat.completions.create(**kwargs)
        except Exception:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            logger.exception(
                "[LLM] 云端大模型调用失败 | model=%s | base_url=%s | elapsed=%dms",
                use_model,
                self.settings.llm_base_url,
                elapsed_ms,
            )
            raise
        msg = response.choices[0].message if response.choices else None
        content = (msg.content if msg else "") or ""
        reasoning = getattr(msg, "reasoning_content", None) or ""
        finish_reason = response.choices[0].finish_reason if response.choices else None
        if not content.strip() and max_tokens is not None and (reasoning or finish_reason == "length"):
            logger.warning(
                "[LLM] 模型思考耗时耗尽 max_tokens=%s (reasoning_chars=%d, finish_reason=%s)，自动取消上限重试 | model=%s",
                max_tokens,
                len(reasoning),
                finish_reason,
                use_model,
            )
            kwargs.pop("max_tokens", None)
            response = client.chat.completions.create(**kwargs)
            msg = response.choices[0].message if response.choices else None
            content = (msg.content if msg else "") or ""
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[LLM] 云端大模型返回成功 | model=%s | output_chars=%d | reasoning_chars=%d | elapsed=%dms",
            use_model,
            len(content),
            len(reasoning),
            elapsed_ms,
        )
        return content.strip()

    def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> Iterator[str]:
        use_model = model or self.settings.llm_model
        if not self.is_configured():
            logger.error("[LLM] 流式调用中止：尚未在 .env 中配置有效的 LLM_API_KEY")
            raise RuntimeError(
                "尚未配置有效的 LLM_API_KEY，请在项目根目录 .env 中填写云端大模型 API Key。"
            )
        client = self._get_client()
        t0 = time.perf_counter()
        first_token_ms: int | None = None
        output_chars = 0
        logger.info(
            "[LLM] 开始流式调用云端大模型 | model=%s | base_url=%s | prompt_chars=%d | max_tokens=%s",
            use_model,
            self.settings.llm_base_url,
            len(system_prompt) + len(user_prompt),
            max_tokens,
        )
        kwargs: dict = {
            "model": use_model,
            "temperature": temperature,
            "stream": True,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        reasoning_chars = 0
        finish_reason: str | None = None

        def _consume_stream(req_kwargs: dict) -> Iterator[str]:
            nonlocal first_token_ms, output_chars, reasoning_chars, finish_reason
            stream = client.chat.completions.create(**req_kwargs)
            for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
                delta_obj = choice.delta
                r_part = getattr(delta_obj, "reasoning_content", None)
                if r_part:
                    reasoning_chars += len(r_part)
                delta = delta_obj.content
                if delta:
                    if first_token_ms is None:
                        first_token_ms = int((time.perf_counter() - t0) * 1000)
                        logger.info(
                            "[LLM] 收到首个流式 Token (TTFT=%dms) | model=%s",
                            first_token_ms,
                            use_model,
                        )
                    output_chars += len(delta)
                    yield delta

        try:
            yield from _consume_stream(kwargs)
            if output_chars == 0 and max_tokens is not None and (reasoning_chars > 0 or finish_reason == "length"):
                logger.warning(
                    "[LLM] 流式输出正文为空（思考耗尽 max_tokens=%s, reasoning_chars=%d, finish_reason=%s），自动取消上限重试 | model=%s",
                    max_tokens,
                    reasoning_chars,
                    finish_reason,
                    use_model,
                )
                retry_kwargs = dict(kwargs)
                retry_kwargs.pop("max_tokens", None)
                yield from _consume_stream(retry_kwargs)
        except Exception:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            logger.exception(
                "[LLM] 云端大模型流式调用失败 | model=%s | base_url=%s | elapsed=%dms",
                use_model,
                self.settings.llm_base_url,
                elapsed_ms,
            )
            raise
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[LLM] 云端大模型流式完成 | model=%s | output_chars=%d | reasoning_chars=%d | finish=%s | ttft=%sms | elapsed=%dms",
            use_model,
            output_chars,
            reasoning_chars,
            finish_reason or "-",
            first_token_ms if first_token_ms is not None else "-",
            elapsed_ms,
        )
