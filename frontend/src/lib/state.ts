import type { Schedule, ShopState, WireEvent } from "./contracts.ts";

/** Reject malformed snapshots instead of replacing a usable board with partial data. */
export function decodeState(value: unknown): ShopState {
  const s = value as ShopState;
  if (!s || !Number.isInteger(s.state_version) || !Number.isFinite(s.now_tick) ||
      !Number.isInteger(s.close_tick) || s.close_tick <= 0 ||
      !Array.isArray(s.jobs) || !Array.isArray(s.bays) || !Array.isArray(s.technicians) ||
      !Array.isArray(s.messages) || !Array.isArray(s.audit) || !s.threads || !s.schedule ||
      s.time_unit !== "five_minute_ticks_from_08:00") throw new Error("Backend returned an invalid shop snapshot.");
  if (Object.keys(s.schedule).length && !scheduleOf(s)) throw new Error("Backend returned an invalid schedule.");
  return s;
}
export function scheduleOf(s: ShopState | null): Schedule | null {
  const p = s?.schedule as Schedule | undefined;
  return p && Number.isInteger(p.state_version) && Array.isArray(p.assignments) &&
    Array.isArray(p.tech_lunches) && Array.isArray(p.bay_blocks) && Array.isArray(p.unscheduled_ids) ? p : null;
}
/** Equal versions are intentional: approval status can change without a shop commit. */
export function mergeSnapshot(current: ShopState | null, incoming: ShopState, minimumVersion = 0): ShopState | null {
  if (incoming.state_version < Math.max(current?.state_version ?? 0, minimumVersion)) return current;
  return incoming;
}
/** A reset or partial snapshot must not erase or rewind the last usable board. */
export function mergeBoard(current: ShopState | null, incoming: ShopState, minimumVersion = 0): ShopState | null {
  const plan = scheduleOf(incoming);
  if (!plan || plan.state_version < (scheduleOf(current)?.state_version ?? 0)) return current;
  return mergeSnapshot(current, incoming, minimumVersion);
}
export function decodeEvent(raw: string): WireEvent {
  const event = JSON.parse(raw);
  if (!["SCHEDULE_UPDATED", "AGENT_LOG", "HITL_REQUIRED", "CUSTOMER_MESSAGE", "KPI_UPDATE"].includes(event.type) ||
      !event.payload || typeof event.payload !== "object") throw new Error("Invalid WebSocket event");
  return event;
}
export function eventVersion(event: WireEvent): number | null {
  return typeof event.payload.state_version === "number" ? event.payload.state_version : null;
}
/** Every event gets a meaningful summary, including explanation-only AGENT_LOGs. */
export function eventDetail(event: WireEvent): string {
  for (const key of ["explanation", "node", "message", "event", "status", "code"]) {
    const value = event.payload[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  if (typeof event.payload.state_version === "number") return `Shop version ${event.payload.state_version}`;
  if (typeof event.payload.approval_id === "string") return `Approval ${event.payload.approval_id}`;
  return event.type.replaceAll("_", " ").toLowerCase();
}
export function clock(tick: number): string {
  const minutes = 480 + tick * 5;
  return `${Math.floor(minutes / 60).toString().padStart(2, "0")}:${(minutes % 60).toString().padStart(2, "0")}`;
}
export function interval(start: number, end: number, close: number): { gridColumn: string } | null {
  const lo = Math.max(0, Math.min(close, start)), hi = Math.max(0, Math.min(close, end));
  return hi > lo ? { gridColumn: `${lo + 1} / ${hi + 1}` } : null;
}
export function metrics(state: ShopState, schedule: Schedule | null) {
  const assignments = schedule?.assignments ?? [];
  const jobs = new Map(state.jobs.map(j => [j.id, j]));
  const capacity = state.technicians.filter(t => !t.absent).reduce((sum, t) =>
    sum + Math.max(0, Math.min(t.shift_end, state.close_tick) - t.shift_start - t.break_duration), 0);
  const work = assignments.reduce((sum, a) => sum + Math.max(0, Math.min(a.end_tick, state.close_tick) - Math.max(0, a.start_tick)), 0);
  const threads = Object.values(state.threads);
  return { utilization: capacity ? Math.round(100 * work / capacity) : 0, scheduled: assignments.length,
    unscheduled: schedule?.unscheduled_ids.length ?? 0,
    revenue: assignments.reduce((sum, a) => sum + (jobs.get(a.job_id)?.revenue ?? 0), 0),
    pending: threads.filter(t => t.status === "pending").length,
    active: threads.filter(t => ["running", "resuming"].includes(t.status)).length };
}
