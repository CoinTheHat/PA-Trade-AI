"""Fetch crypto & global news from CoinGecko."""

import asyncio
import logging

import aiohttp

logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=15)


async def fetch_coingecko_news(limit: int = 10) -> list[dict]:
    """Fetch latest crypto news from CoinGecko (free, no API key).

    Returns list of {title, description, source}.
    """
    url = "https://api.coingecko.com/api/v3/news"

    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    logger.warning("CoinGecko news API returned %d", resp.status)
                    return []
                data = await resp.json()

        articles = data.get("data", data) if isinstance(data, dict) else data
        if not isinstance(articles, list):
            articles = []

        results = []
        for art in articles[:limit]:
            results.append({
                "title": art.get("title", ""),
                "description": (art.get("description", "") or "")[:200],
                "source": art.get("author", art.get("source", "")),
            })
        return results

    except Exception as e:
        logger.warning("CoinGecko news fetch failed: %s", e)
        return []


async def fetch_all_news(config: dict) -> list[dict]:
    """Fetch news from CoinGecko.

    Returns max 10 news items.
    """
    news = await fetch_coingecko_news(limit=10)
    logger.info("News fetched: %d items from CoinGecko", len(news))
    return news


def format_news_for_prompt(news: list[dict]) -> str:
    """Format news list into a string for LLM prompt."""
    if not news:
        return "Haber bulunamadi."

    lines = []
    for i, item in enumerate(news, 1):
        title = item.get("title", "")
        source = item.get("source", "")
        lines.append(f"{i}. {title} — {source}")

    return "\n".join(lines)
