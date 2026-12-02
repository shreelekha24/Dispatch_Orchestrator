"""FastAPI entry point for the skeleton's liveness endpoint."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Dispatch Orchestrator", version="0.1.0")


class HealthResponse(BaseModel):
    """Liveness response before versioned shop state is implemented."""

    status: Literal["ok"] = "ok"
    state_version: int = 0


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Report liveness with the initial, unchanged state version."""
    return HealthResponse()
