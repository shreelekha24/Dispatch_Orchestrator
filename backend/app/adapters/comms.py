"""Customer transport boundary; in-app and normalized Telegram share the same messages."""

from collections.abc import Awaitable, Callable


class CommsAdapter:
    """Publish locally; an authenticated external Telegram sender can be added later."""

    def __init__(self, publish: Callable[[str, dict], Awaitable[None]]) -> None:
        self.publish = publish

    async def send(self, message: dict) -> None:
        """No external messaging occurs in the local prototype."""
        await self.publish("CUSTOMER_MESSAGE", message)
