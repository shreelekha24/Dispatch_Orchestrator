"use client";
import { useState } from "react";
import type { Assignment, Diff, ShopState, Thread } from "../lib/contracts";
import { clock } from "../lib/state";
import { chaosPayload, decisionPayload, intakeParts, mutate, MutationError, presets, threadBadge } from "../lib/controls";

function Where({a}: {a: Assignment}) {
  return <span>{clock(a.start_tick)}–{clock(a.end_tick)} · {a.bay_id} / {a.tech_id}</span>;
}
export function DiffRows({diff}: {diff: Diff}) {
  return <div className="diff-rows">
    {diff.newly_scheduled.map(a => <p key={a.job_id}><b>{a.job_id}</b> <em>Scheduled</em><Where a={a}/></p>)}
    {diff.moved.map(m => <p key={m.job_id}><b>{m.job_id}</b><Where a={m.old}/><span>→</span><Where a={m.new}/><em>{m.delta_mins > 0 ? "+" : ""}{m.delta_mins} min</em></p>)}
    {diff.bumped.map(a => <p key={a.job_id}><b>{a.job_id}</b><em>Removed from schedule</em><Where a={a}/></p>)}
    {!diff.newly_scheduled.length && !diff.moved.length && !diff.bumped.length && <p>No assignment changes.</p>}
  </div>;
}
export function Approval({id, thread, version, mock, refresh}: {
  id: string; thread: Thread; version: number; mock: boolean; refresh: () => void;
}) {
  const [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [conflict, setConflict] = useState(false), [editing, setEditing] = useState(true);
  const [parts, setParts] = useState(() => intakeParts(thread)), [priority, setPriority] = useState("");
  const badge = threadBadge(thread, version, conflict);
  const stale = badge.tone === "stale";
  const pending = thread.status === "pending";
  // Actual intake reviews contain estimator entries; chaos-only reviews contain none.
  const editable = Boolean(thread.review?.estimates.length);
  const run = async (body: unknown) => {
    setBusy(true); setMessage("");
    try {
      const result = await mutate("/api/hitl/" + encodeURIComponent(id) + "/resume", "POST", body, mock);
      setMessage(result.status === "queued" ? "Edited proposal queued for a new solve and review." : "Decision accepted: " + result.status);
      setEditing(false); refresh();
    } catch (error) {
      if (error instanceof MutationError && error.code === "STALE_STATE") setConflict(true);
      setMessage(error instanceof MutationError && error.code === "EDIT_UNSUPPORTED" ?
        "This approval came from a chaos event. Use Approve or Reject without edits." :
        error instanceof Error ? error.message : "Request failed.");
      refresh();
    } finally { setBusy(false); }
  };
  return <details className="approval-thread" open={pending && !stale}><summary><span className={"thread-state " + badge.tone}>
    {badge.label}</span> {id}</summary>
    <p>Snapshot v{thread.base_version}</p>
    {thread.review?.description && <p className="order-description">Description: {thread.review.description}</p>}
    {thread.review?.reasons.map(r => <span className="reason" key={r}>{r.replaceAll("_"," ")}</span>)}
    {pending && <div className="approval-actions">
      <button className="approve-primary" disabled={mock || busy || stale} onClick={() => void run(decisionPayload("approve"))}>Approve</button>
      <button className="reject-secondary" disabled={mock || busy} onClick={() => void run(decisionPayload("reject"))}>Reject</button>
      {editable && <button disabled={mock || busy || stale} onClick={() => setEditing(!editing)}>{editing ? "Hide parts editor" : "Edit Parts"}</button>}
    </div>}
    {pending && stale && <p>This candidate is no longer current. Reject it, then submit a fresh request.</p>}
    {mock && <p>Demo mode: mutations are disabled.</p>}
    {pending && editable && editing && <form className="edit-form" onSubmit={e => {e.preventDefault(); void run({
      decision:"edit", modified_parts:parts.split(",").map(p => p.trim()).filter(Boolean),
      ...(priority ? {priority_override:priority} : {}),
    });}}>
      <label>Replacement parts (comma separated)<input value={parts} onChange={e => setParts(e.target.value)}/></label>
      <label>Priority<select value={priority} onChange={e => setPriority(e.target.value)}><option value="">Keep current priority</option><option>urgent</option><option>waiter</option><option>dropoff</option></select></label>
      <button disabled={busy || mock || stale}>Submit edits for review</button>
    </form>}
    {message && <p role="status">{message}</p>}
    {thread.review?.diff && <><DiffRows diff={thread.review.diff}/><details><summary>Inspect JSON</summary><pre>{JSON.stringify(thread.review.diff,null,2)}</pre></details></>}
  </details>;
}
export function ShopControls({state, mock, refresh, onReset}: {
  state: ShopState; mock: boolean; refresh: () => void; onReset: () => void;
}) {
  const [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [shift, setShift] = useState(state.autonomy.max_auto_shift_mins);
  const [cost, setCost] = useState(state.autonomy.auto_approve_parts_usd);
  const [protect, setProtect] = useState(state.autonomy.protect_waiter_sla);
  const [targetJob, setTargetJob] = useState("");
  const [targetBay, setTargetBay] = useState("B5");
  const [targetTech, setTargetTech] = useState("");
  const run = async (path: string, method: "POST" | "PATCH", body: unknown, reset = false) => {
    setBusy(true); setMessage("");
    try {
      await mutate(path, method, body, mock);
      if (reset) { onReset(); setConfirm(false); }
      setMessage(reset ? "Reset accepted. Restoring the 10:30 baseline; versions continue increasing." : path === "/api/settings/autonomy" ? "Guardrails saved. The current schedule is unchanged." : "Proposal accepted. Watch Agent activity for any required approval.");
      refresh();
    } catch (error) { setMessage(error instanceof Error ? error.message : "Request failed."); }
    finally { setBusy(false); }
  };
  return <details className="panel shop-controls"><summary>Shop controls <span>Chaos simulator · Autonomy guardrails · Reset</span></summary>
    {mock && <p className="notice">Demo mode: connect to the live backend to use these controls.</p>}
    <div className="controls-grid"><section><h3>Chaos Simulator</h3><div className="chaos-buttons">
      {presets.map(p => <button key={p.type} disabled={mock || busy || (
        ["PARTS_DELAY","NO_SHOW","JOB_OVERRUN"].includes(p.type) &&
        !state.jobs.some(j => j.status === (p.type === "JOB_OVERRUN" ? "in_progress" : "pending"))
      )} onClick={() => {
        const body = chaosPayload(p.type,state);
        if (["PARTS_DELAY","NO_SHOW","JOB_OVERRUN"].includes(p.type) && targetJob) body.job_id=targetJob;
        if (p.type==="IOT_BAY_BLOCK") body.bay_id=targetBay;
        if (p.type==="TECH_ABSENT" && targetTech) body.tech_id=targetTech;
        void run("/api/events/chaos","POST",body);
      }}>{p.label}</button>)}
    </div><label>Job target (optional)<select value={targetJob} onChange={e=>setTargetJob(e.target.value)}>
      <option value="">Automatic eligible job</option>{state.jobs.filter(j=>j.status!=="completed").map(j=><option key={j.id} value={j.id}>{j.id} · {j.status}</option>)}
    </select></label><label>Blocked bay<select value={targetBay} onChange={e=>setTargetBay(e.target.value)}>{state.bays.map(b=><option key={b.id}>{b.id}</option>)}</select></label>
    <label>Absent technician<select value={targetTech} onChange={e=>setTargetTech(e.target.value)}><option value="">Automatic present technician</option>{state.technicians.map(t=><option key={t.id}>{t.id}</option>)}</select></label>
    <div>
    </div><p className="muted">Events use current shop time ({clock(state.now_tick)}). Proposals may require approval.</p></section>
    <form onSubmit={e => {e.preventDefault();void run("/api/settings/autonomy","PATCH",{
      max_auto_shift_mins:shift,auto_approve_parts_usd:cost,protect_waiter_sla:protect,
    });}}><h3>Autonomy Guardrails</h3>
      <label>Maximum automatic shift (minutes)<input type="number" required min={0} max={540} value={shift} onChange={e => setShift(Number(e.target.value))}/></label>
      <label>Automatic parts cost limit ($)<input type="number" required min={0} max={100000} value={cost} onChange={e => setCost(Number(e.target.value))}/></label>
      <label className="check-label"><input type="checkbox" checked={protect} onChange={e => setProtect(e.target.checked)}/> Protect waiter SLA</label>
      <button disabled={mock || busy}>Save guardrails</button></form>
    <section><h3>Shop Reset</h3><p>Restore 14 ROs at 10:30. Clear chaos, offers and pending proposals. Versions keep increasing.</p>
      {!confirm ? <button disabled={mock || busy} onClick={() => setConfirm(true)}>Reset Shop</button> :
      <div role="alert"><p>Discard current shop changes and restore the seeded day?</p>
        <button disabled={mock || busy} onClick={() => void run("/api/shop/reset","POST",{},true)}>Confirm Reset</button>
        <button disabled={busy} onClick={() => setConfirm(false)}>Cancel</button></div>}
    </section></div>{message && <p className="control-result" role="status">{message}</p>}
  </details>;
}
