"""Live backend with candidate planning and checkpointed LangGraph approvals."""

import asyncio
import hmac
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, replace
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder

from .agents.nodes.customer import alternatives
from .api.contracts import Chaos, Decision, Inbound, Policy, RescheduleRequest, TechAction
from .api.events import EventError, apply_chaos, apply_tech
from .api.hub import Hub
from .api.service import BackendService, schedule_payload
from .llm.adapter import LLMAdapter
from .solver.cpsat_solver import solve_schedule
from .solver.models import Shop, SolveResult
from .state.memory import InMemoryStateStore
from .state.redis_store import RedisStateStore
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
        load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
        selected = store
        if selected is None:
            kind = os.getenv("STATE_STORE", "memory")
            if kind not in ("memory", "in_memory", "redis"):
                raise ValueError("STATE_STORE must be memory or redis")
            selected = (
                RedisStateStore.from_env(load_seed())
                if kind == "redis"
                else InMemoryStateStore(load_seed())
            )
        application.state.telegram_updates = set()
        application.state.service = BackendService(selected, Hub(), solver, adapter)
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
                "jobs": [*[asdict(j) for j in state.shop.jobs], *state.archived_orders.values()],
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
                "storage": getattr(service().store, "storage_name", "in_memory"),
                "audit": service().audit,
                "execution_history": state.history,
            }
        )

    @application.post("/api/events/chaos", status_code=202)
    async def chaos(event: Chaos) -> dict:
        return await mutate(lambda state: apply_chaos(state, event), event.type)

    @application.post("/api/customer/orders/{ro_id}/reschedule-options")
    async def reschedule_options(ro_id: str, request: RescheduleRequest) -> dict:
        state = await service().store.read()
        job = next((j for j in state.shop.jobs if j.id == ro_id), None)
        if job is None or state.customers.get(ro_id, {}).get("customer_id") != request.customer_id:
            raise HTTPException(404, "Repair order not found for this customer")
        if job.status != "pending":
            raise HTTPException(409, "Only pending repair orders can be rescheduled")
        if state.result is None or state.result.schedule is None:
            raise HTTPException(409, "No committed schedule is available")
        offer = await asyncio.to_thread(
            alternatives, state.shop, state.result.schedule, ro_id, True
        )
        saved = await service().store.save_offer(
            state.shop.state_version, request.customer_id, offer
        )
        if saved is None:
            raise HTTPException(
                409, {"code": "STALE_OFFER", "message": "Shop changed; refresh options"}
            )
        await service().hub.publish(
            "AGENT_LOG",
            {
                "event": "RESCHEDULE_OPTIONS",
                "state_version": saved.shop.state_version,
                "message": "Customer options refreshed",
            },
        )
        return {**offer, "offer_version": offer["state_version"]}

    async def close_order(ro_id: str, status: str, customer_id: str | None = None) -> dict:
        async with service().lock:
            state = await service().store.read()
            if (
                customer_id is not None
                and state.customers.get(ro_id, {}).get("customer_id") != customer_id
            ):
                raise HTTPException(404, "Repair order not found for this customer")
            if service().pending is not None:
                raise HTTPException(409, "Planning in progress; refresh and retry")
            saved = await service().store.close_order(state.shop.state_version, ro_id, status)
            if saved is None:
                raise HTTPException(409, "Order is no longer eligible; refresh and retry")
            service().generation += 1
            service().audit.append(
                {"event": status.upper(), "proposed_version": saved.shop.state_version}
            )
            await service().hub.publish(
                "AGENT_LOG",
                {
                    "event": status.upper(),
                    "job_id": ro_id,
                    "state_version": saved.shop.state_version,
                },
            )
            payload = schedule_payload(saved)
            payload["diff"] = {"newly_scheduled": [], "moved": [], "bumped": []}
            await service().hub.publish("SCHEDULE_UPDATED", payload)
            await service().hub.publish(
                "KPI_UPDATE", {"state_version": saved.shop.state_version, "hard_violations": 0}
            )
            await service().comms.send(saved.messages[-1])
            return {"status": status, "state_version": saved.shop.state_version}

    @application.post("/api/customer/orders/{ro_id}/cancel")
    async def cancel_order(ro_id: str, request: RescheduleRequest) -> dict:
        return await close_order(ro_id, "canceled", request.customer_id)

    @application.post("/api/manager/orders/{ro_id}/confirm-followup")
    async def confirm_followup(ro_id: str) -> dict:
        return await close_order(ro_id, "followup_confirmed")

    @application.post("/api/manager/orders/{ro_id}/retry-slot", status_code=202)
    async def retry_slot(ro_id: str) -> dict:
        def change(state: Snapshot) -> None:
            if (
                state.result is None
                or state.result.schedule is None
                or ro_id not in state.result.schedule.unscheduled_ids
            ):
                raise EventError("Order is not awaiting a slot")
            job = next(
                (j for j in state.shop.jobs if j.id == ro_id and j.status == "pending"), None
            )
            if job is None:
                raise EventError("Order is no longer pending")
            ready = state.deferred.get(ro_id, {}).get("ready_tick", job.ready_tick)
            state.shop = replace(
                state.shop,
                jobs=tuple(
                    replace(j, ready_tick=ready) if j.id == ro_id else j for j in state.shop.jobs
                ),
            )
            state.deferred.pop(ro_id, None)
            state.offers.pop(ro_id, None)

        return await mutate(change, "MANAGER_RETRY_SLOT")

    @application.post("/api/tech/action", status_code=202)
    async def technician_action(event: TechAction) -> dict:
        return await mutate(lambda state: apply_tech(state, event), event.action)

    @application.patch("/api/settings/autonomy")
    async def autonomy(policy: Policy) -> dict:
        values = policy.model_dump(exclude_none=True)
        if not values:
            raise HTTPException(422, "Supply at least one autonomy setting")
        state = await service().update_policy(values)
        return {
            "status": "saved",
            "state_version": state.shop.state_version,
            "now_tick": state.shop.now_tick,
            "autonomy": state.policy,
        }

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

    @application.post("/api/comms/telegram")
    async def telegram(request: Request) -> dict:
        """Verify optional secret and normalize standard text Updates to web intake."""
        secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
        supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if secret and not hmac.compare_digest(secret.encode(), supplied.encode()):
            raise HTTPException(403, "Invalid Telegram webhook secret")
        update = await request.json()
        message = update.get("message") if isinstance(update, dict) else None
        if (
            not isinstance(message, dict)
            or not isinstance(message.get("text"), str)
            or not message["text"].strip()
        ):
            return {"ok": True, "ignored": True}
        chat = message.get("chat")
        if not isinstance(chat, dict) or type(chat.get("id")) is not int:
            return {"ok": True, "ignored": True}
        update_id = update.get("update_id")
        if type(update_id) is not int:
            raise HTTPException(422, "Telegram text updates require integer update_id")
        if update_id in application.state.telegram_updates:
            return {"ok": True, "duplicate": True}
        text = message["text"]
        if len(text) > 4000:
            raise HTTPException(422, "Telegram text exceeds intake limit")
        inbound = Inbound(
            channel="telegram",
            thread_id=f"telegram-{chat['id']}-{update_id}",
            customer_id=f"telegram:{chat['id']}",
            text=text,
        )
        result = await intake(inbound)
        application.state.telegram_updates.add(update_id)
        # Bounded retry deduplication; durable delivery is a separate deployment concern.
        if len(application.state.telegram_updates) > 10000:
            application.state.telegram_updates = {update_id}
        await service().comms.send(
            {
                "channel": "telegram",
                "customer_id": inbound.customer_id,
                "thread_id": inbound.thread_id,
                "sender": message.get("from", {}),
                "message": "Service request queued for planning and any required manager approval.",
            }
        )
        return {"ok": True, **result}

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
