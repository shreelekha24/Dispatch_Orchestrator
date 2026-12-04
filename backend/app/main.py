"""Live backend with candidate planning and checkpointed LangGraph approvals."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder

from .api.contracts import Chaos, Decision, Inbound, Policy, TechAction
from .api.events import EventError, apply_chaos, apply_tech
from .api.hub import Hub
from .api.service import BackendService, schedule_payload
from .llm.adapter import LLMAdapter
from .solver.cpsat_solver import solve_schedule
from .solver.models import Shop, SolveResult
from .state.memory import InMemoryStateStore
from .state.seed import load_seed
from .state.store import Snapshot, StateStore


def create_app(
    store: StateStore | None = None,
    solver: Callable[[Shop], SolveResult] = solve_schedule,
    adapter: LLMAdapter | None = None,
) -> FastAPI:
    """Create an isolated app; inject storage and solver for concurrency tests."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.service = BackendService(
            store if store is not None else InMemoryStateStore(load_seed()), Hub(), solver, adapter
        )
        await application.state.service.start()
        try:
            yield
        finally:
            await application.state.service.close()

    application = FastAPI(title="Dispatch Orchestrator", version="0.2.0", lifespan=lifespan)

    def service() -> BackendService:
        return application.state.service

    async def mutate(change: Callable[[Snapshot], None], label: str) -> dict:
        try:
            state = await service().submit(change, label)
        except EventError as error:
            raise HTTPException(409, str(error)) from error
        return {
            "status": "accepted",
            "state_version": state.shop.state_version,
            "now_tick": state.shop.now_tick,
        }

    @application.get("/health")
    async def health() -> dict:
        state = await service().store.read()
        return {"status": "ok", "state_version": state.shop.state_version}

    @application.get("/api/shop/state")
    async def shop_state() -> dict:
        state = await service().store.read()
        return jsonable_encoder(
            {
                **asdict(state.shop),
                "time_unit": "five_minute_ticks_from_08:00",
                "schedule": schedule_payload(state),
                "solving": service().pending is not None,
                "autonomy": state.policy,
                "threads": service().threads,
                "messages": state.messages,
                "error": state.error,
                "agent_mode": "langgraph",
                "offers": state.offers,
                "deferred": state.deferred,
                "customers": state.customers,
                "storage": "in_memory",
                "audit": service().audit,
                "execution_history": state.history,
            }
        )

    @application.post("/api/events/chaos", status_code=202)
    async def chaos(event: Chaos) -> dict:
        return await mutate(lambda state: apply_chaos(state, event), event.type)

    @application.post("/api/tech/action", status_code=202)
    async def technician_action(event: TechAction) -> dict:
        return await mutate(lambda state: apply_tech(state, event), event.action)

    @application.patch("/api/settings/autonomy")
    async def autonomy(policy: Policy) -> dict:
        values = policy.model_dump(exclude_none=True)
        if not values:
            raise HTTPException(422, "Supply at least one autonomy setting")
        return await mutate(lambda state: state.policy.update(values), "AUTONOMY_UPDATED")

    @application.post("/api/shop/reset", status_code=202)
    async def reset() -> dict:
        state = await service().reset()
        return {
            "status": "accepted",
            "state_version": state.shop.state_version,
            "now_tick": state.shop.now_tick,
        }

    @application.post("/api/comms/inbound", status_code=202)
    async def intake(message: Inbound) -> dict:
        try:
            return await service().inbound(message)
        except EventError as error:
            raise HTTPException(
                409, {"code": str(error).split(":")[0], "message": str(error)}
            ) from error

    @application.post("/api/comms/telegram", status_code=202)
    async def telegram(message: Inbound) -> dict:
        """Normalized Telegram transport; public webhook authentication remains separate."""
        return await intake(message.model_copy(update={"channel": "telegram"}))

    @application.post("/api/hitl/{thread_id}/resume", status_code=202)
    async def resume(thread_id: str, decision: Decision) -> dict:
        try:
            return await service().resume(thread_id, decision)
        except EventError as error:
            raise HTTPException(
                409, {"code": str(error).split(":")[0], "message": str(error)}
            ) from error

    @application.websocket("/ws")
    async def websocket(socket: WebSocket) -> None:
        hub = service().hub
        queue = await hub.connect(socket)

        async def send() -> None:
            while True:
                message = await queue.get()
                if message is None:
                    await socket.close(code=1013)
                    return
                await asyncio.wait_for(socket.send_json(message), timeout=5)

        async def receive() -> None:
            while True:
                await socket.receive_text()

        tasks = {asyncio.create_task(send()), asyncio.create_task(receive())}
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                with suppress(WebSocketDisconnect, RuntimeError, OSError, TimeoutError):
                    task.result()
        except asyncio.CancelledError:
            # Client disconnect may cancel the ASGI scope before receive returns.
            pass
        finally:
            hub.disconnect(socket)
            for task in tasks:
                task.cancel()
            with suppress(asyncio.CancelledError):
                await asyncio.gather(*tasks, return_exceptions=True)

    return application


app = create_app()
