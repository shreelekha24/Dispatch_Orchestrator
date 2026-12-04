"""Verify curl -> real Uvicorn -> state and WebSocket, then stop the test server."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Use an ephemeral local port without touching a running development app."""
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl is None:
        raise RuntimeError("curl is required for the live acceptance check")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"

    def request(path: str, payload: dict | None = None) -> dict:
        args = [curl, "--silent", "--show-error", "--fail", "--max-time", "5", base + path]
        if payload is not None:
            args += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
        result = subprocess.run(
            args,
            input=json.dumps(payload) if payload is not None else None,
            text=True,
            capture_output=True,
            timeout=8,
            check=True,
        )
        return json.loads(result.stdout)

    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            "1",
        ],
        cwd=ROOT,
        env={**os.environ, "LLM_ENABLED": "false", "LANGSMITH_TRACING": "false"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("Uvicorn exited before startup")
            try:
                request("/health")
                break
            except subprocess.CalledProcessError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Uvicorn startup timeout")
        before = request("/api/shop/state")
        with connect(
            f"ws://127.0.0.1:{port}/ws", open_timeout=5, close_timeout=2, proxy=None
        ) as websocket:
            accepted = request("/api/events/chaos", {"type": "URGENT_WALK_IN"})
            for _ in range(40):
                message = json.loads(websocket.recv(timeout=15))
                if message["type"] == "HITL_REQUIRED":
                    request(
                        "/api/hitl/" + message["payload"]["thread_id"] + "/resume",
                        {"decision": "approve"},
                    )
                if message["type"] == "SCHEDULE_UPDATED":
                    break
            else:
                raise AssertionError("No SCHEDULE_UPDATED received")
            after = request("/api/shop/state")
            assert after["state_version"] == accepted["state_version"]
            assert message["payload"]["state_version"] == after["state_version"]
            assert len(after["jobs"]) == len(before["jobs"]) + 1
            assert message["payload"]["assignments"] == after["schedule"]["assignments"]
            assert after["error"] is None
            print(
                "PASS: curl POST /api/events/chaos changed /api/shop/state "
                f"({len(before['jobs'])} -> {len(after['jobs'])} jobs, "
                f"version {before['state_version']} -> {after['state_version']})"
            )
            print("PASS: real WebSocket received matching SCHEDULE_UPDATED")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()
