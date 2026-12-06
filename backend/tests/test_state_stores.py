"""The same isolated state-store contract runs on memory and a fake Redis transport."""

import asyncio
import json
from dataclasses import replace
from time import monotonic

import pytest

from backend.app.solver.cpsat_solver import solve_schedule
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.redis_store import RedisStateStore, UpstashClient
from backend.app.state.seed import load_seed


class FakeRedis:
    """In-process command emulator for the small transport surface, including atomic CAS."""

    def __init__(self):
        self.data, self.expiry = {}, {}
        self.lock = asyncio.Lock()

    async def execute_command(self, command, *args):
        async with self.lock:
            if command == "GET":
                return self.data.get(args[0])
            if command == "SET":
                self.data[args[0]] = args[1]
                if len(args) > 2:
                    self.expiry[args[0]] = monotonic() + int(args[3]) / 1000
                return "OK"
            if command == "PTTL":
                return max(-2, int(1000 * (self.expiry.get(args[0], 0) - monotonic())))
            if command == "EVAL":
                _, count, *rest = args
                keys, values = rest[:count], rest[count:]
                previous, encoded, version, bays, techs, offers, policy = values
                current = self.data.get(keys[0])
                if (previous == "__absent__" and current is not None) or (
                    previous != "__absent__" and previous != current
                ):
                    return 0
                for key, value in zip(
                    keys,
                    (encoded, version, json.loads(bays), json.loads(techs), offers, policy),
                    strict=True,
                ):
                    self.data[key] = value
                return 1
            raise AssertionError(f"Unexpected command {command}")

    async def aclose(self):
        pass


@pytest.mark.parametrize("kind", ["memory", "redis"])
def test_shared_store_contract(kind):
    async def run():
        shop = load_seed()
        client = FakeRedis()
        store = InMemoryStateStore(shop) if kind == "memory" else RedisStateStore(shop, client)
        original = await store.read()
        copy = await store.read()
        copy.policy["max_auto_shift_mins"] = 999
        assert (await store.read()) == original
        await asyncio.gather(*(store.update(lambda s: None) for _ in range(5)))
        assert (await store.read()).shop.state_version == 5
        assert await store.commit(0, solve_schedule(shop)) is None
        current = await store.read()
        result = solve_schedule(current.shop)
        assert result.schedule is not None
        invalid = replace(result, schedule=replace(result.schedule, assignments=()))
        with pytest.raises(ValueError):
            await store.commit(5, invalid)
        assert (await store.read()) == current
        assert await store.commit(5, result)
        candidate = await store.read()
        candidate.shop = replace(candidate.shop, state_version=6)
        candidate.result = replace(result, schedule=replace(result.schedule, state_version=6))
        candidate.offers["test"] = {"slots": []}
        assert await store.promote(5, candidate)
        assert await store.promote(5, candidate) is None
        await store.update(lambda s: setattr(s, "shop", load_seed()))
        reset = await store.read()
        assert reset.shop.now_tick == 30 and reset.shop.state_version == 7
        await store.save_threads({"approval-1": {"status": "pending", "base_version": 7}})
        assert (await store.load_threads())["approval-1"]["status"] == "pending"
        await store.touch_debounce()
        assert 0 < await store.debounce_remaining() <= 0.5
        await store.close()
        if kind == "redis":
            reopened = RedisStateStore(shop, client)
            assert (await reopened.read()).shop.state_version == 7
            assert client.data["shop:state_version"] == "7"
            assert len(client.data["shop:bays"]) == 8
            assert len(client.data["shop:technicians"]) == 6
            assert json.loads(client.data["shop:offers"]) == reset.offers

    asyncio.run(run())


def test_two_redis_clients_share_atomic_versions():
    async def run():
        client = FakeRedis()
        a, b = RedisStateStore(load_seed(), client), RedisStateStore(load_seed(), client)
        await asyncio.gather(*(store.update(lambda s: None) for store in [a, b] * 5))
        assert (await a.read()).shop.state_version == 10
        assert (await b.read()).shop.state_version == 10

    asyncio.run(run())


def test_upstash_requires_explicit_token():
    with pytest.raises(ValueError):
        UpstashClient("https://example.invalid", "")


def test_redis_app_restart_preserves_shop_and_invalidates_orphaned_reviews():
    from fastapi.testclient import TestClient

    from backend.app.main import create_app

    client = FakeRedis()
    store = RedisStateStore(load_seed(), client)
    with TestClient(create_app(store=store)) as api:
        assert api.get("/api/shop/state").json()["storage"] == "redis"
        api.portal.call(
            store.save_threads, {"approval-12": {"status": "pending", "base_version": 0}}
        )
        api.portal.call(store.update, lambda state: None)
    with TestClient(create_app(store=RedisStateStore(load_seed(), client))) as api:
        state = api.get("/api/shop/state").json()
        assert state["state_version"] == 1
        assert state["threads"]["approval-12"]["status"] == "stale"
        assert api.app.state.service.counter == 12


def test_upstash_rest_transport_with_mock_http():
    import httpx

    async def run():
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"result": "OK"})

        transport = UpstashClient("https://redis.example.invalid", "mock-token")
        await transport.http.aclose()
        transport.http = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer mock-token"}
        )
        try:
            assert await transport.execute_command("SET", "key", "value") == "OK"
            assert json.loads(calls[0].content) == ["SET", "key", "value"]
            assert calls[0].headers["Authorization"] == "Bearer mock-token"
        finally:
            await transport.aclose()

    asyncio.run(run())
