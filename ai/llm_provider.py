"""
LLM Provider — abstract interface + Claude / Grok implementations.

Supports multiple LLM backends through a factory pattern.
xAI Grok uses OpenAI-compatible API (https://api.x.ai/v1).
"""

import json
import os
from abc import ABC, abstractmethod
from typing import Optional

from core.utils import get_logger

logger = get_logger(__name__)


class LLMProvider(ABC):
    """Abstract base for LLM providers."""

    @abstractmethod
    async def generate(self, prompt: str, system: str = "", max_tokens: int = 2000) -> str:
        """Generate a response from the LLM.

        Args:
            prompt: User prompt
            system: System prompt
            max_tokens: Maximum response tokens

        Returns:
            Response text.
        """
        pass

    @abstractmethod
    async def generate_json(self, prompt: str, system: str = "", max_tokens: int = 2000) -> dict:
        """Generate a JSON response from the LLM.

        Returns:
            Parsed JSON dict.
        """
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """Check if the LLM service is reachable."""
        pass


class ClaudeProvider(LLMProvider):
    """Anthropic Claude API provider."""

    def __init__(self, api_key: str, model: str = "claude-sonnet-4-20250514"):
        self.api_key = api_key
        self.model = model
        self._client = None

    def _get_client(self):
        """Lazy-init the Anthropic client."""
        if self._client is None:
            try:
                import anthropic
                self._client = anthropic.AsyncAnthropic(api_key=self.api_key)
            except ImportError:
                raise ImportError("anthropic package not installed. Run: pip install anthropic")
        return self._client

    async def generate(self, prompt: str, system: str = "", max_tokens: int = 2000) -> str:
        """Generate text response via Claude API."""
        client = self._get_client()

        try:
            kwargs = {
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            }
            if system:
                kwargs["system"] = system

            response = await client.messages.create(**kwargs)

            text = ""
            for block in response.content:
                if hasattr(block, "text"):
                    text += block.text

            return text

        except Exception as e:
            logger.error("Claude API error: %s", e)
            raise

    async def generate_json(self, prompt: str, system: str = "", max_tokens: int = 2000) -> dict:
        """Generate a JSON response via Claude API."""
        # Add JSON instruction to prompt
        json_prompt = prompt + "\n\nRespond ONLY with valid JSON, no extra text."

        text = await self.generate(json_prompt, system, max_tokens)

        # Parse JSON from response
        try:
            # Try direct parse
            return json.loads(text)
        except json.JSONDecodeError:
            # Try to extract JSON from markdown code block
            if "```json" in text:
                json_str = text.split("```json")[1].split("```")[0].strip()
                return json.loads(json_str)
            elif "```" in text:
                json_str = text.split("```")[1].split("```")[0].strip()
                return json.loads(json_str)
            else:
                logger.error("Failed to parse JSON from Claude response: %s", text[:200])
                return {"error": "Failed to parse JSON", "raw": text[:500]}

    async def health_check(self) -> bool:
        """Check Claude API connectivity."""
        try:
            await self.generate("Say 'ok'", max_tokens=10)
            return True
        except Exception:
            return False


class GrokProvider(LLMProvider):
    """xAI Grok API provider (OpenAI-compatible)."""

    def __init__(self, api_key: str, model: str = "grok-4-1-fast-non-reasoning"):
        self.api_key = api_key
        self.model = model
        self._client = None

    def _get_client(self):
        """Lazy-init the OpenAI client pointing to xAI endpoint."""
        if self._client is None:
            try:
                from openai import AsyncOpenAI
                self._client = AsyncOpenAI(
                    api_key=self.api_key,
                    base_url="https://api.x.ai/v1",
                )
            except ImportError:
                raise ImportError("openai package not installed. Run: pip install openai")
        return self._client

    async def generate(self, prompt: str, system: str = "", max_tokens: int = 2000) -> str:
        """Generate text response via Grok API."""
        client = self._get_client()

        try:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})

            response = await client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.7,
            )

            return response.choices[0].message.content or ""

        except Exception as e:
            logger.error("Grok API error: %s", e)
            raise

    async def generate_json(self, prompt: str, system: str = "", max_tokens: int = 2000) -> dict:
        """Generate a JSON response via Grok API."""
        json_prompt = prompt + "\n\nRespond ONLY with valid JSON, no extra text."

        text = await self.generate(json_prompt, system, max_tokens)

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            if "```json" in text:
                json_str = text.split("```json")[1].split("```")[0].strip()
                return json.loads(json_str)
            elif "```" in text:
                json_str = text.split("```")[1].split("```")[0].strip()
                return json.loads(json_str)
            else:
                logger.error("Failed to parse JSON from Grok response: %s", text[:200])
                return {"error": "Failed to parse JSON", "raw": text[:500]}

    async def health_check(self) -> bool:
        """Check Grok API connectivity."""
        try:
            await self.generate("Say 'ok'", max_tokens=10)
            return True
        except Exception:
            return False

    async def generate_with_image(
        self,
        prompt: str,
        image_base64: str,
        image_media_type: str = "image/png",
        system: str = "",
        max_tokens: int = 1500,
    ) -> str:
        """Vision: prompt + base64 görsel → Grok yanıtı (OpenAI image_url formatı)."""
        client = self._get_client()
        try:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            data_url = f"data:{image_media_type};base64,{image_base64}"
            messages.append({
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": prompt},
                ],
            })
            response = await client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.3,
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.error("Grok vision API error: %s", e)
            raise


class DeepSeekProvider(LLMProvider):
    """DeepSeek API provider (OpenAI-compatible)."""

    def __init__(self, api_key: str, model: str = "deepseek-chat"):
        self.api_key = api_key
        self.model = model
        self._client = None

    def _get_client(self):
        """Lazy-init the OpenAI client pointing to DeepSeek endpoint."""
        if self._client is None:
            try:
                from openai import AsyncOpenAI
                self._client = AsyncOpenAI(
                    api_key=self.api_key,
                    base_url="https://api.deepseek.com",
                )
            except ImportError:
                raise ImportError("openai package not installed. Run: pip install openai")
        return self._client

    async def generate(self, prompt: str, system: str = "", max_tokens: int = 2000) -> str:
        """Generate text response via DeepSeek API."""
        client = self._get_client()

        try:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})

            response = await client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.7,
            )

            # DeepSeek cache performance logging
            if hasattr(response, 'usage') and response.usage:
                usage = response.usage
                cache_hit = getattr(usage, 'prompt_cache_hit_tokens', 0) or 0
                cache_miss = getattr(usage, 'prompt_cache_miss_tokens', 0) or 0
                if cache_hit or cache_miss:
                    total = cache_hit + cache_miss
                    hit_pct = (cache_hit / total * 100) if total > 0 else 0
                    logger.info(
                        "DeepSeek cache: hit=%d miss=%d total=%d (%.0f%% cached)",
                        cache_hit, cache_miss, total, hit_pct,
                    )

            return response.choices[0].message.content or ""

        except Exception as e:
            logger.error("DeepSeek API error: %s", e)
            raise

    async def generate_json(self, prompt: str, system: str = "", max_tokens: int = 2000) -> dict:
        """Generate a JSON response via DeepSeek API."""
        json_prompt = prompt + "\n\nRespond ONLY with valid JSON, no extra text."

        text = await self.generate(json_prompt, system, max_tokens)

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            if "```json" in text:
                json_str = text.split("```json")[1].split("```")[0].strip()
                return json.loads(json_str)
            elif "```" in text:
                json_str = text.split("```")[1].split("```")[0].strip()
                return json.loads(json_str)
            else:
                logger.error("Failed to parse JSON from DeepSeek response: %s", text[:200])
                return {"error": "Failed to parse JSON", "raw": text[:500]}

    async def health_check(self) -> bool:
        """Check DeepSeek API connectivity."""
        try:
            await self.generate("Say 'ok'", max_tokens=10)
            return True
        except Exception:
            return False


def get_provider(config: dict) -> LLMProvider:
    """Factory: create an LLM provider from config.

    Config format:
        {
            "provider": "grok",
            "api_key": "xai-...",
            "model": "grok-4-1-fast-non-reasoning"
        }
    """
    provider_name = config.get("provider", "grok")

    # Config'den al (once specific key name, if not then fallback to general), yoksa environment variable'dan al
    api_key = (
        config.get(f"{provider_name}_api_key")
        or config.get("api_key", "")
        or os.environ.get(f"{provider_name.upper()}_API_KEY", "")
        or os.environ.get("AI_API_KEY", "")
    )

    if provider_name == "grok":
        model = config.get("model", "grok-4-1-fast-non-reasoning")
        if not api_key:
            raise ValueError("Grok API key not configured")
        return GrokProvider(api_key=api_key, model=model)

    if provider_name == "deepseek":
        model = config.get("model", "deepseek-chat")
        if not api_key:
            raise ValueError("DeepSeek API key not configured")
        return DeepSeekProvider(api_key=api_key, model=model)

    if provider_name == "claude":
        model = config.get("model", "claude-sonnet-4-20250514")
        if not api_key:
            raise ValueError("Claude API key not configured")
        return ClaudeProvider(api_key=api_key, model=model)

    raise ValueError(f"Unknown LLM provider: {provider_name}")
