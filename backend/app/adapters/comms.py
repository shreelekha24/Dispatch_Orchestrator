"""Local hub delivery with optional, bounded Telegram Bot API replies."""

import logging
import os
from collections.abc import Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)


class CommsAdapter:
    """No Bot API client or request is created without an explicit token."""

    def __init__(
        self,
        publish: Callable[[str, dict], Awaitable[None]],
        token: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.publish = publish
        self.token = (os.getenv("TELEGRAM_BOT_TOKEN", "") if token is None else token).strip()
        self.client = client
        self.owns_client = client is None

    async def telegram(self, chat_id: str, text: str) -> None:
        if not self.token:
            return
        try:
            if self.client is None:
                self.client = httpx.AsyncClient(timeout=8)
            response = await self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": chat_id, "text": text[:4000]},
            )
            if response.status_code != 200:
                logger.warning("Telegram delivery failed")
        except Exception:
            logger.warning("Telegram delivery unavailable")

    async def send(self, message: dict) -> None:
        await self.publish("CUSTOMER_MESSAGE", message)
        if message.get("channel") == "telegram":
            customer = message.get("customer_id", "")
            if customer.startswith("telegram:"):
                text = (
                    message.get("text")
                    or message.get("message")
                    or (
                        f"Update for {message.get('job_id', 'your repair order')}. "
                        f"{len(message.get('slots', []))} same-day slot choices available."
                    )
                )
                await self.telegram(customer.removeprefix("telegram:"), text)

    async def close(self) -> None:
        if self.client is not None and self.owns_client:
            await self.client.aclose()
