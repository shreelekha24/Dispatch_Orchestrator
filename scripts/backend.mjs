// Launch the local virtual environment consistently on Windows and Unix.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

const python = process.env.PYTHON ?? (
  process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python"
);
const args = [
  "-m", "uvicorn", "backend.app.main:app",
  "--host", "0.0.0.0", "--port", "8000", "--workers", "1",
];
if (existsSync(".env")) args.push("--env-file", ".env");

const server = spawn(python, args, { stdio: "inherit" });
server.on("error", (error) => {
  console.error("Backend failed to start. Follow the README setup instructions.", error.message);
  process.exitCode = 1;
});
server.on("exit", (code) => { process.exitCode = code ?? 1; });
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => server.kill(signal));
}
