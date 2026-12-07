"use client";
import { useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import type { Assignment, FeedEvent, Json, ShopState, Slot } from "../lib/contracts";
import { clock, eventDetail, interval, metrics, scheduleOf } from "../lib/state";
import { Approval, ShopControls } from "./controls";
import { useShop } from "../lib/use-shop";
import { customerLabel, managerFollowup } from "../lib/roles";
import { groupApprovalThreads } from "../lib/controls";
import { CustomerView } from "./customer";
import { TechnicianView } from "./technician";

export function LoadingBoard() {
  return <main className="shell"><p className="eyebrow">TEK-QUBIT / SERVICE OPERATIONS</p>
    <h1>Dispatch control</h1><p>Connecting to your shop…</p>
    <div className="skeleton" role="status" aria-label="Loading schedule">{Array.from({length: 8}, (_, i) => <div key={i} />)}</div>
    <a href="?mock=1">Explore the demo board</a></main>;
}
export default function ManagerEntry() {
  const params = useSearchParams();
  return <Manager key={params.get("mock") === "1" ? "mock" : "live"} mock={params.get("mock") === "1"} />;
}
function Manager({ mock }: { mock: boolean }) {
  const { state, board, connection, error, events, retry, refresh, clearActivity } = useShop(mock);
  const [role, setRole] = useState("Manager");
  const [selected, select] = useState<Assignment | null>(null);
  const [queueBusy, setQueueBusy] = useState(false), [queueMessage, setQueueMessage] = useState("");
  const handleQueue = async (id: string, action: "retry-slot" | "confirm-followup") => {
    setQueueBusy(true);
    try { await managerFollowup(id,action,mock);setQueueMessage(action === "retry-slot" ? "Slot attempt queued; review any approval." : "Next-day follow-up confirmed.");refresh(); }
    catch(error){setQueueMessage(error instanceof Error?error.message:"Request failed");refresh();}
    finally{setQueueBusy(false);}
  };
  const schedule = scheduleOf(board);
  const kpi = state ? metrics(board ?? state, schedule) : null;
  const pending = Object.values(state?.threads ?? {}).filter(t => t.status === "pending").length;
  const active = Object.values(state?.threads ?? {}).filter(t => ["running", "resuming"].includes(t.status)).length;
  const currentJob = board?.jobs.find(j => j.id === selected?.job_id);
  return <div className="app">
    <aside className="rail" aria-label="Application"><div className="brand">T<span>Q</span></div>
      <span className="rail-active" title="Dispatch">▦</span><span className="rail-caption">OPERATIONS</span>
      <span className="rail-bottom">01</span></aside>
    <main className="workspace">
      <header className="topbar"><div><span className="eyebrow">TEK-QUBIT <span className="slash">/</span> SERVICE OPERATIONS</span>
        <h1>Dispatch control <span className="prototype">PROTOTYPE</span></h1></div>
        <div className="top-actions"><span className={"connection " + connection} role="status"><i />{connection}</span>
          <label className="role-label">View <select aria-label="Role" value={role} onChange={e => setRole(e.target.value)}>
            <option>Manager</option><option>Technician</option><option>Customer</option></select></label>
          <span className="avatar" aria-label={role + " profile"}>{role[0]}</span></div></header>
      <div hidden={role !== "Customer"}>{state && <CustomerView state={state} events={events} mock={mock} refresh={refresh}/>}</div>
      <div hidden={role !== "Technician"}>{state && <TechnicianView state={state} mock={mock} refresh={refresh}/>}</div>
      {mock && <div className="mock-notice">DEMO MODE <span>Illustrative shop snapshot · no backend connection</span><Link href="/">Switch to live →</Link></div>}
      {error && <div className="error" role="alert">{error} <button onClick={retry}>Retry connection</button><a href="?mock=1">Open demo</a></div>}
      {state?.error && <div className="error" role="alert">{state.error.code}: {state.error.message}</div>}
      <div hidden={role !== "Manager"}>
      {state && <ShopControls key={JSON.stringify(state.autonomy)} state={state} mock={mock} refresh={refresh} onReset={clearActivity} />}
      <section className="kpis" aria-label="Shop KPIs">
        <Kpi label="Planned utilization" value={kpi ? kpi.utilization + "%" : "—"} note="Scheduled work / available shift" />
        <Kpi label="Scheduled ROs" value={kpi?.scheduled ?? "—"} note={`${kpi?.unscheduled ?? "—"} awaiting a slot`} />
        <Kpi label="Scheduled revenue" value={kpi ? "$" + kpi.revenue.toLocaleString("en-US") : "—"} note="Planned value · not realized" />
        <Kpi label="Approvals" value={state ? pending : "—"} note={`${active} processing · pending review`} accent={pending > 0} />
        <Kpi label="Last solve" value={schedule ? Math.round(schedule.solve_time_ms) + " ms" : "—"}
          note={schedule ? `Gap ${schedule.optimality_gap_pct === null ? "not certified" : schedule.optimality_gap_pct.toFixed(2) + "%"}` : "Waiting for first schedule"} />
      </section>
      <section className="panel board-panel" aria-label="Dispatch schedule">
        <div className="panel-heading"><div><p className="eyebrow">TODAY’S WORKSHOP</p><h2>Bay schedule <span>{board?.bays.length ?? 8} bays</span></h2></div>
          <div className="board-status"><span className="clock">{clock(state?.now_tick ?? 30)}</span>
            <span>{state?.solving ? "● Planning candidate…" : connection === "reconnecting" ? "Retaining last schedule" : "Committed schedule"}</span>
            <small>v{schedule?.state_version ?? "—"} · 5-minute ticks</small></div></div>
        <div className="legend"><span className="urgent-dot">Urgent</span><span className="waiter-dot">Waiter</span><span className="dropoff-dot">Drop-off</span><span>▣ Locked work</span><span>▧ Bay block</span><span className="lunch-dot">Tech lunch</span></div>
        {board && schedule ? <div className="board-scroll"><div className="gantt" style={{minWidth: 1080}}>
          <div className="gantt-row axis"><div className="row-label">RESOURCE <small>08:00–17:00</small></div>
            <div className="timeline axis-timeline" style={{gridTemplateColumns: `repeat(${board.close_tick}, minmax(0, 1fr))`}}>
              {Array.from({length: Math.floor(board.close_tick / 6) + 1}, (_, i) => i * 6).map(t =>
                <span key={t} className="axis-time" style={{left: `${t / board.close_tick * 100}%`}}>{clock(t)}</span>)}
            </div></div>
          {board.bays.map(bay => <div className="gantt-row" key={bay.id}>
            <div className="row-label"><strong>{bay.id}</strong><small>{bay.kind.replaceAll("_", " ")}</small></div>
            <div className="timeline" style={{gridTemplateColumns: `repeat(${board.close_tick}, minmax(0, 1fr))`}}>
              <Grid close={board.close_tick} now={state?.now_tick ?? board.now_tick} />
              {schedule.bay_blocks.filter(b => b.bay_id === bay.id).map((b, i) => {
                const style = interval(b.start_tick, b.end_tick, board.close_tick);
                return style && <div key={i} className="bay-block" style={style} title={`Bay blocked ${clock(b.start_tick)}–${clock(b.end_tick)}`}>▧ Blocked</div>;
              })}
              {schedule.assignments.filter(a => a.bay_id === bay.id).map(a => {
                const j = board.jobs.find(j => j.id === a.job_id);
                const style = interval(a.start_tick, a.end_tick, board.close_tick);
                return style && <button key={a.job_id} data-job-id={a.job_id} onClick={() => select(a)}
                  className={`job ${j?.tier ?? "dropoff"} ${j?.locked ? "locked" : ""}`} style={style}
                  title={`${a.job_id} · ${j?.skills.join(", ") ?? "Unknown job"} · ${a.tech_id} · ${clock(a.start_tick)}–${clock(a.end_tick)}`}>
                  <strong>{j?.locked ? "▣ " : ""}{a.job_id}</strong><span>{j?.skills.join(" / ") ?? "Unmatched RO"} · {a.tech_id}</span></button>;
              })}
            </div></div>)}
          <div className="lunch-heading">TECH LUNCHES <span>45-minute breaks · aligned to shop time</span></div>
          {board.technicians.map(tech => <div key={tech.id} className="gantt-row lunch-row"><div className="row-label"><strong>{tech.id}</strong><small>{tech.absent ? "ABSENT" : "LUNCH"}</small></div>
            <div className="timeline" style={{gridTemplateColumns: `repeat(${board.close_tick}, minmax(0, 1fr))`}}>
              <Grid close={board.close_tick} now={state?.now_tick ?? board.now_tick} />
              {schedule.tech_lunches.filter(l => l.tech_id === tech.id).map(l => {
                const style = interval(l.start_tick, l.end_tick, board.close_tick);
                return style && <div className="lunch" style={style} key={l.start_tick} title={`${tech.id} lunch ${clock(l.start_tick)}–${clock(l.end_tick)}`}>{clock(l.start_tick)}–{clock(l.end_tick)}</div>;
              })}
            </div></div>)}
        </div></div> : <div className="board-empty" role="status"><h3>{error ? "The shop is currently unavailable" : "Loading the workshop"}</h3><p>The schedule will appear here when a valid snapshot arrives.</p><button onClick={retry}>Retry</button><a href="?mock=1">Explore demo data →</a></div>}
        <div className="board-footer"><span>All times are shop virtual time</span><span>{schedule?.assignments.length ?? 0} assignments · {schedule?.relaxation_level ? `Relaxation level ${schedule.relaxation_level}` : "Standard constraints"}</span></div>
      </section>
      <section className="unscheduled panel"><h2>Awaiting a slot <span>{schedule?.unscheduled_ids.length ?? 0}</span></h2>
        {queueMessage && <p role="status">{queueMessage}</p>}
        {schedule?.assignments.filter(a => a.start_tick >= (board?.close_tick ?? 108) || a.end_tick <= 0).map(a =>
          <p key={a.job_id} className="notice">{a.job_id}: {clock(a.start_tick)}–{clock(a.end_tick)} falls outside the visible shop horizon.</p>)}
        <div className="waiting-list">{schedule?.unscheduled_ids.length ? schedule.unscheduled_ids.map(id => {
          const job = board?.jobs.find(j => j.id === id);
          return <div className="waiting-job" key={id}><strong>{id}</strong><span>Customer: {customerLabel(state,id)}</span><span>{job?.skills.join(" / ") ?? "Unknown RO"}</span><small>{state?.deferred[id] ? "Manager follow-up" : job?.oem_backorder ? "OEM backorder" : "Unscheduled"}</small>
            <button disabled={mock||queueBusy||Boolean(state?.solving)} onClick={()=>void handleQueue(id,"retry-slot")}>Try slot today</button>
            <button disabled={mock||queueBusy||Boolean(state?.solving)} onClick={()=>void handleQueue(id,"confirm-followup")}>Confirm next-day</button></div>;
        }) : <p className="muted">{schedule ? "Every repair order has a slot." : "Waiting for schedule."}</p>}</div></section>
      <Terminal state={state} events={events} mock={mock} refresh={refresh} />
      </div>
      {!state && role !== "Manager" && <div className="board-empty" role="status">Loading the shop. <button onClick={retry}>Retry</button></div>}
      <footer className="page-footer">TEK-QUBIT <span>Autonomous Appointment & Dispatch Orchestrator</span><span>{role === "Customer" ? "Customer portal" : role + " workspace"}</span></footer>
    </main>
    {selected && <div className="modal-backdrop" onClick={() => select(null)}><section className="job-detail" role="dialog" aria-modal="true" aria-label="Repair order details" onClick={e => e.stopPropagation()}>
      <button className="close" onClick={() => select(null)} autoFocus>Close ×</button><p className="eyebrow">REPAIR ORDER</p><h2>{selected.job_id}</h2>
      <p>{currentJob?.skills.join(" / ")} · {currentJob?.tier} · {currentJob?.status}</p><p>{selected.bay_id} / {selected.tech_id} · {clock(selected.start_tick)}–{clock(selected.end_tick)}</p>
      <p>Customer: {customerLabel(state,selected.job_id)}</p>
      <p className="order-description">Description: {currentJob?.description || "Not recorded"}</p>
      <p>P80: {currentJob ? currentJob.duration_ticks * 5 + " min (before technician efficiency)" : "Unavailable"}</p>
      <p>P50: {state?.customers[selected.job_id] ? state.customers[selected.job_id].p50_ticks * 5 + " min" : "Not supplied by backend"}</p>
      <p>Ready: {currentJob ? clock(currentJob.ready_tick) : "—"} · Promised: {currentJob ? clock(currentJob.promised_tick) : "—"}</p>
      <p>{currentJob?.oem_backorder ? "OEM backorder" : "Parts readiness included in ready time"}</p>
    </section></div>}
  </div>;
}
function Kpi({label, value, note, accent = false}: {label: string; value: string | number; note: string; accent?: boolean}) {
  return <div className={"kpi " + (accent ? "attention" : "")}><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}
function Grid({close, now}: {close: number; now: number}) {
  return <><div className="grid-lines" style={{backgroundSize: `${600 / close}% 100%`}} />
    {now >= 0 && now <= close && <div className="now-line" aria-label={`Current time ${clock(now)}`} style={{left: `${now / close * 100}%`}} />}</>;
}
function Detail({value}: {value: Json}) {
  if (value === null) return null;
  if (typeof value !== "object") return <span>{String(value)}</span>;
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}
function SlotMessage({message}: {message: Record<string, Json>}) {
  const slots = Array.isArray(message.slots) ? message.slots as unknown as Slot[] : [];
  return <div><strong>{typeof message.job_id === "string" ? message.job_id : "Customer update"}</strong>
    {slots.map(slot => <p key={slot.option}>Option {slot.option}: {clock(slot.start_tick)}–{clock(slot.end_tick)} · {slot.bay_id} / {slot.tech_id}</p>)}
    {message.notice != null ? <Detail value={message.notice} /> : !slots.length ? <Detail value={message.text ?? message.message ?? message} /> : null}
  </div>;
}
function Terminal({state, events, mock, refresh}: {state: ShopState | null; events: FeedEvent[]; mock: boolean; refresh: () => void}) {
  const { active, past } = groupApprovalThreads(state?.threads ?? {}, state?.state_version ?? 0);
  return <section className="panel terminal"><div className="panel-heading"><div><p className="eyebrow">DECISIONS, EXPLAINED</p><h2>Agent activity</h2></div><span className="terminal-label">● EVENT STREAM</span></div>
    <div className="terminal-content">
      <div className="review-column" role="region" aria-label="Approval threads and customer messages" tabIndex={0}><h3>Approval threads</h3>
        {active.length ? active.map(([id, thread]) =>
          <Approval key={id} id={id} thread={thread} version={state!.state_version} mock={mock} refresh={refresh} />
        ) : <p className="muted">No current pending approvals.</p>}
        {past.length > 0 && <details className="past-threads"><summary>Past threads ({past.length})</summary>
          {past.map(([id, thread]) => <Approval key={id} id={id} thread={thread}
            version={state!.state_version} mock={mock} refresh={refresh} />)}
        </details>}
        <h3>Customer messages</h3>{state?.messages.length ? state.messages.slice(-20).map((m, i) => <div className="customer-message" key={i}><SlotMessage message={m} /></div>) : <p className="muted">No messages yet.</p>}
      </div>
      <div className="log-column" role="log" aria-live="polite" aria-label="Live agent events">
        {events.length ? events.map(event => <details key={event.id}><summary><time>{event.received}</time><b>{event.type}</b><span>{eventDetail(event)}</span></summary><pre>{JSON.stringify(event.payload, null, 2)}</pre></details>) : <p className="muted">Listening for solver and agent events…</p>}
        {state?.audit.slice().reverse().map((a, i) => <div className="audit" key={i}><span>QUEUED</span><b>{a.event}</b><span>proposal v{a.proposed_version}</span></div>)}
      </div>
    </div></section>;
}
