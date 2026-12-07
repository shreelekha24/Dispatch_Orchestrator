"""Redis snapshot persistence with atomic CAS; supports Redis TCP and Upstash REST."""

import json
import os
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict
from typing import Any

import httpx
from pydantic import TypeAdapter
from redis.asyncio import Redis

from ..solver.models import Shop, SolveResult
from .memory import InMemoryStateStore
from .store import Snapshot

CODEC = TypeAdapter(Snapshot)
CAS = """
local current = redis.call('GET', KEYS[1])
if ARGV[1] == '__absent__' then
  if current then return 0 end
elseif current ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[2])
redis.call('SET', KEYS[2], ARGV[3])
redis.call('DEL', KEYS[3], KEYS[4])
local bays = cjson.decode(ARGV[4])
for id, value in pairs(bays) do
  redis.call('HSET', KEYS[3], id, cjson.encode(value))
  redis.call('HSET', string.gsub(KEYS[3], ':bays$', ':bay:') .. id, 'data', cjson.encode(value))
end
local techs = cjson.decode(ARGV[5])
for id, value in pairs(techs) do
  redis.call('HSET', KEYS[4], id, cjson.encode(value))
  local key = string.gsub(KEYS[4], ':technicians$', ':tech:') .. id
  redis.call('HSET', key, 'data', cjson.encode(value))
end
redis.call('SET', KEYS[5], ARGV[6])
redis.call('SET', KEYS[6], ARGV[7])
return 1
"""


class UpstashClient:
    """Minimal Redis command transport over authenticated HTTPS."""

    def __init__(self, url: str, token: str) -> None:
        if not url.startswith("https://") or not token.strip():
            raise ValueError("Upstash HTTPS requires UPSTASH_REDIS_TOKEN")
        self.url = url.rstrip("/")
        self.http = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=8)

    async def execute_command(self, *args: Any) -> Any:
        response = await self.http.post(self.url, json=list(args))
        if response.status_code != 200:
            raise RuntimeError("Upstash command failed")
        body = response.json()
        if "error" in body:
            raise RuntimeError("Upstash rejected command")
        return body.get("result")

    async def aclose(self) -> None:
        await self.http.aclose()


class RedisStateStore:
    """Share validated mutation semantics with memory, atomically persist their result."""

    storage_name = "redis"

    def __init__(self, shop: Shop, client: Any, prefix: str = "shop") -> None:
        self.initial = Snapshot(shop)
        self.client = client
        self.prefix = prefix

    @classmethod
    def from_env(cls, shop: Shop) -> "RedisStateStore":
        url = os.getenv("UPSTASH_REDIS_URL") or os.getenv("REDIS_URL", "")
        if url.startswith("https://"):
            client = UpstashClient(url, os.getenv("UPSTASH_REDIS_TOKEN", ""))
        elif url.startswith(("redis://", "rediss://")):
            client = Redis.from_url(url, decode_responses=True, socket_timeout=8)
        else:
            raise ValueError("STATE_STORE=redis requires a Redis or Upstash URL")
        return cls(shop, client)

    async def _cas(self, previous: str | None, state: Snapshot) -> bool:
        keys = [
            f"{self.prefix}:{suffix}"
            for suffix in (
                "snapshot",
                "state_version",
                "bays",
                "technicians",
                "offers",
                "autonomy_policy",
            )
        ]
        # LangGraph checkpoints may restore tuple containers as lists.
        normalized = CODEC.validate_python(asdict(state))
        encoded = CODEC.dump_json(normalized).decode()
        assignments = (
            state.result.schedule.assignments if state.result and state.result.schedule else ()
        )
        return bool(
            await self.client.execute_command(
                "EVAL",
                CAS,
                len(keys),
                *keys,
                previous if previous is not None else "__absent__",
                encoded,
                str(state.shop.state_version),
                json.dumps(
                    {
                        b.id: {
                            **asdict(b),
                            "blocks": [asdict(v) for v in state.shop.blocks if v.bay_id == b.id],
                            "assignments": [asdict(a) for a in assignments if a.bay_id == b.id],
                        }
                        for b in state.shop.bays
                    }
                ),
                json.dumps(
                    {
                        t.id: {
                            **asdict(t),
                            "skills": sorted(t.skills),
                            "assignments": [asdict(a) for a in assignments if a.tech_id == t.id],
                        }
                        for t in state.shop.technicians
                    }
                ),
                json.dumps(state.offers),
                json.dumps(state.policy),
            )
        )

    async def _raw(self) -> str:
        raw = await self.client.execute_command("GET", f"{self.prefix}:snapshot")
        if raw is None:
            await self._cas(None, self.initial)
            raw = await self.client.execute_command("GET", f"{self.prefix}:snapshot")
        if raw is None:
            raise RuntimeError("Redis snapshot unavailable")
        return raw.decode() if isinstance(raw, bytes) else raw

    async def read(self) -> Snapshot:
        return CODEC.validate_json(await self._raw())

    async def update_policy(self, values: dict) -> Snapshot:
        result = await self._mutate("update_policy", values)
        assert result is not None
        return result

    async def close_order(self, version: int, job_id: str, status: str) -> Snapshot | None:
        return await self._mutate("close_order", version, job_id, status)

    async def save_offer(self, version: int, customer_id: str, offer: dict) -> Snapshot | None:
        return await self._mutate("save_offer", version, customer_id, offer)

    async def _mutate(self, method: str, *args: Any) -> Snapshot | None:
        for _ in range(16):
            raw = await self._raw()
            current = CODEC.validate_json(raw)
            memory = InMemoryStateStore(current.shop)
            memory._state = deepcopy(current)
            result = await getattr(memory, method)(*args)
            if result is None:
                return None
            if await self._cas(raw, result):
                return result
        raise RuntimeError("Redis contention; retry the operation")

    async def update(self, change: Callable[[Snapshot], None]) -> Snapshot:
        result = await self._mutate("update", change)
        assert result is not None
        return result

    async def commit(self, version: int, result: SolveResult) -> Snapshot | None:
        return await self._mutate("commit", version, result)

    async def promote(self, version: int, candidate: Snapshot) -> Snapshot | None:
        return await self._mutate("promote", version, candidate)

    async def touch_debounce(self) -> None:
        await self.client.execute_command("SET", f"{self.prefix}:debounce_lock", "1", "PX", 500)

    async def debounce_remaining(self) -> float:
        ttl = await self.client.execute_command("PTTL", f"{self.prefix}:debounce_lock")
        return max(0, int(ttl)) / 1000

    async def save_threads(self, threads: dict) -> None:
        """Persist review metadata, not executable LangGraph checkpoints."""
        await self.client.execute_command(
            "SET", f"{self.prefix}:pending_approvals", json.dumps(threads)
        )

    async def load_threads(self) -> dict:
        raw = await self.client.execute_command("GET", f"{self.prefix}:pending_approvals")
        return json.loads(raw) if raw else {}

    async def close(self) -> None:
        await self.client.aclose()
