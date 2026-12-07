"""Resolve poe.ninja's public build preview image for an analyzed build."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import Request, build_opener

from .analysis_input import classify_analysis_input
from .poe_ninja_pob import _PoeNinjaRedirectHandler, _is_poe_ninja_https_url

LOGGER = logging.getLogger(__name__)
_CARD_CACHE_SECONDS = 600
_CARD_MISS_CACHE_SECONDS = 60
_CARD_CACHE_MAX = 64


def public_build_card_url(source_url: str) -> str | None:
    """Build the card endpoint for a validated public profile or PoB share."""
    try:
        parsed = classify_analysis_input(source_url)
    except ValueError:
        return None
    if parsed.kind not in {"poe_ninja", "poe_ninja_pob"}:
        return None
    path = urlsplit(parsed.value).path.rstrip("/") + "/card/current.png"
    return urlunsplit(("https", "poe.ninja", path, "", ""))


class PoeNinjaCardResolver:
    """Check that an official public card is a PNG before sending its URL."""

    def __init__(self, timeout_seconds: int = 15):
        self.timeout_seconds = max(5, min(int(timeout_seconds), 30))
        self._cache: OrderedDict[str, tuple[float, str | None]] = OrderedDict()

    async def resolve(self, source_url: str) -> str | None:
        card_url = public_build_card_url(source_url)
        if card_url is None:
            return None
        now = time.monotonic()
        cached = self._cache.get(card_url)
        if cached and cached[0] > now:
            self._cache.move_to_end(card_url)
            return cached[1]
        if cached:
            self._cache.pop(card_url, None)

        try:
            result = await asyncio.to_thread(self._probe_card, card_url)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            LOGGER.debug("poe.ninja card probe failed (%s)", type(exc).__name__)
            result = None
        ttl = _CARD_CACHE_SECONDS if result else _CARD_MISS_CACHE_SECONDS
        self._cache[card_url] = (time.monotonic() + ttl, result)
        self._cache.move_to_end(card_url)
        while len(self._cache) > _CARD_CACHE_MAX:
            self._cache.popitem(last=False)
        return result

    def _probe_card(self, card_url: str) -> str | None:
        request = Request(
            card_url,
            method="HEAD",
            headers={
                "Accept": "image/png",
                "User-Agent": "AstrBot-PoE2DB (+https://github.com/xiaoliz1/astrbot_plugin_poe2db)",
            },
        )
        opener = build_opener(_PoeNinjaRedirectHandler())
        with opener.open(request, timeout=self.timeout_seconds) as response:
            final_url = response.geturl()
            card_prefix = unquote(urlsplit(card_url).path.removesuffix("current.png"))
            final_path = unquote(urlsplit(final_url).path)
            path_segments = final_path.split("/")
            if (
                not _is_poe_ninja_https_url(final_url)
                or any(seg in {".", ".."} or "\\" in seg for seg in path_segments)
                or not final_path.startswith(card_prefix)
                or not final_path.endswith(".png")
                or getattr(response, "status", 200) != 200
                or response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                != "image/png"
            ):
                return None
            return final_url
