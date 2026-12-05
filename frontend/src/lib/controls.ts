import type { ShopState, Thread } from "./contracts.ts";
export type ChaosType = "URGENT_WALK_IN" | "IOT_BAY_BLOCK" | "TECH_ABSENT" | "PARTS_DELAY" | "NO_SHOW" | "JOB_OVERRUN";
export const presets: { type: ChaosType; label: string }[] = [
  {type:"URGENT_WALK_IN",label:"Urgent walk-in"},{type:"IOT_BAY_BLOCK",label:"Block bay"},
  {type:"TECH_ABSENT",label:"Technician absent"},{type:"PARTS_DELAY",label:"Parts delay"},
  {type:"NO_SHOW",label:"Customer no-show"},{type:"JOB_OVERRUN",label:"+30 min overrun"},
];
export function chaosPayload(type: ChaosType, state: ShopState) {
  const job = state.jobs.find(j => j.status === (type === "JOB_OVERRUN" ? "in_progress" : "pending"));
  return { type, event_tick: state.now_tick,
    job_id: ["PARTS_DELAY","NO_SHOW","JOB_OVERRUN"].includes(type) ? job?.id ?? null : null,
    tech_id: type === "TECH_ABSENT" ? state.technicians.find(t => !t.absent)?.id ?? null : null,
    bay_id: type === "IOT_BAY_BLOCK" ? state.bays.find(b => b.id === "B5")?.id ?? state.bays[0]?.id ?? null : null,
    delay_minutes: type === "PARTS_DELAY" ? 90 : 30, can_move: true, oem_backorder: false };
}
export function isStale(thread: Thread, version: number) {
  if (["committed", "approved", "rejected"].includes(thread.status)) return false;
  return ["stale", "superseded"].includes(thread.status) ||
    (["pending", "running", "resuming"].includes(thread.status) && thread.base_version < version);
}
/** Terminal outcomes outrank both version changes and a previously seen 409. */
export function threadBadge(thread: Thread, version: number, conflict = false) {
  if (["committed", "approved"].includes(thread.status)) return { label: "APPROVED", tone: "approved" };
  if (thread.status === "rejected") return { label: "REJECTED", tone: "rejected" };
  if (isStale(thread, version) || (conflict && thread.status === "pending")) {
    return { label: "STALE / SUPERSEDED", tone: "stale" };
  }
  return { label: thread.status.toUpperCase(), tone: thread.status };
}
/** Backend approval IDs are monotonic; unknown IDs fall back to arrival order. */
export function groupApprovalThreads(threads: Record<string, Thread>, version: number) {
  const numericIds = Object.keys(threads).every(id => /^approval-(\d+)$/.test(id));
  const newest = Object.entries(threads).map(([id, thread], index) => ({ id, thread, index }))
    .sort((a, b) => {
      const left = /^approval-(\d+)$/.exec(a.id), right = /^approval-(\d+)$/.exec(b.id);
      return numericIds && left && right ? Number(right[1]) - Number(left[1]) : b.index - a.index;
    });
  const active: [string, Thread][] = [], past: [string, Thread][] = [];
  for (const { id, thread } of newest) {
    (thread.status === "pending" && !isStale(thread, version) ? active : past).push([id, thread]);
  }
  return { active, past };
}
export function decisionPayload(decision: "approve" | "reject") { return { decision }; }
export function intakeParts(thread: Thread): string {
  return (thread.review?.inventory ?? []).flatMap(row => {
    if (!row || typeof row !== "object" || Array.isArray(row) || !Array.isArray(row.parts)) return [];
    return row.parts.flatMap(part => part && typeof part === "object" && !Array.isArray(part) &&
      typeof part.part === "string" ? [part.part] : []);
  }).join(", ");
}
export class MutationError extends Error {
  code: string;
  constructor(code: string, message: string) { super(message); this.code = code; }
}
export async function mutate(path: string, method: "POST" | "PATCH", body: unknown, mock: boolean) {
  if (mock) throw new MutationError("MOCK_MODE", "Controls are disabled in demo mode.");
  const response = await fetch(path, {method, headers: {"Content-Type":"application/json"},
    body: JSON.stringify(body), signal: AbortSignal.timeout(20000)});
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    throw new MutationError(typeof detail === "object" && !Array.isArray(detail) ? detail.code ?? "REQUEST_FAILED" : "REQUEST_FAILED",
      typeof detail === "object" && !Array.isArray(detail) ? detail.message ?? "Request failed" : typeof detail === "string" ? detail : "Invalid request. Refresh and try again.");
  }
  return result;
}
