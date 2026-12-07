export type Skill = "LUBE" | "BRAKES" | "SUSPENSION" | "ENGINE" | "TRANSMISSION" | "EV" | "GENERAL";
/** JSON contracts from backend/app/main.py, solver/models.py and api/hub.py. */
export type Tier = "urgent" | "waiter" | "dropoff";
export type BayKind = "STANDARD" | "HEAVY_LIFT" | "EV_CHARGER";
export interface Assignment { job_id: string; tech_id: string; bay_id: string; start_tick: number; end_tick: number }
export interface Job { id: string; description?: string; skills: string[]; duration_ticks: number; bay_type: BayKind; tier: Tier; revenue: number; ready_tick: number; promised_tick: number; status: "pending" | "awaiting_slot" | "in_progress" | "completed" | "canceled" | "followup_confirmed"; locked: Assignment | null; oem_backorder: boolean }
export interface Technician { id: string; skills: string[]; efficiency_percent: number; shift_start: number; shift_end: number; break_start: number; break_end: number; break_duration: number; absent: boolean }
export interface Bay { id: string; kind: BayKind }
export interface BayBlock { bay_id: string; start_tick: number; end_tick: number; new: boolean }
export interface Lunch { tech_id: string; start_tick: number; end_tick: number }
export interface Diff { newly_scheduled: Assignment[]; bumped: Assignment[]; moved: { job_id: string; old: Assignment; new: Assignment; delta_mins: number }[] }
export interface Schedule { state_version: number; solve_time_ms: number; optimality_gap_pct: number | null; relaxation_level: number; assignments: Assignment[]; tech_lunches: Lunch[]; bay_blocks: BayBlock[]; unscheduled_ids: string[] }
export interface Slot extends Assignment { option: number }
export interface Notice { code: string; manager_follow_up: boolean; next_day_queue_available: boolean; multi_day_schedule_created: boolean }
export interface Offer { job_id: string; state_version: number; slots: Slot[]; notice: Notice | null; next_day_option: string }
export type Json = null | string | number | boolean | Json[] | { [key: string]: Json };
export interface Thread { status: string; base_version: number; error_type?: string; review?: { description?: string; approval_id: string; base_version: number; reasons: string[]; diff: Diff; inventory: Json[]; estimates: Json[] } }
export interface ShopState {
  jobs: Job[]; technicians: Technician[]; bays: Bay[];
  now_tick: number; close_tick: number; blocks: BayBlock[]; previous: Assignment[];
  state_version: number; fixed_lunches: Lunch[]; time_unit: "five_minute_ticks_from_08:00";
  schedule: Schedule | Record<string, never>; solving: boolean;
  autonomy: { max_auto_shift_mins: number; auto_approve_parts_usd: number; protect_waiter_sla: boolean };
  threads: Record<string, Thread>; messages: Record<string, Json>[];
  error: { code: string; message: string; violations?: string[]; manager_hitl_required: boolean } | null;
  agent_mode: "langgraph"; offers: Record<string, Offer>;
  deferred: Record<string, { status: string; reason: string; manager_follow_up: boolean }>;
  customers: Record<string, { customer_id: string; thread_id: string; channel: string; p50_ticks: number; p80_ticks: number; parts: Record<string, Json>[] }>;
  storage: "in_memory" | "redis"; audit: { event: string; proposed_version: number }[]; execution_history: Assignment[];
}
export type EventKind = "SCHEDULE_UPDATED" | "AGENT_LOG" | "HITL_REQUIRED" | "CUSTOMER_MESSAGE" | "KPI_UPDATE";
export interface WireEvent { type: EventKind; payload: Record<string, Json> }
export interface FeedEvent extends WireEvent { id: number; received: string }
