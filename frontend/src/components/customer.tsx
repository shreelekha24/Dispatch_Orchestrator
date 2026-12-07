"use client";
import { useState } from "react";
import type { FeedEvent, Offer, ShopState } from "../lib/contracts";
import { clock, scheduleOf } from "../lib/state";
import { mutate } from "../lib/controls";
import { cancelBooking, customerMessage, customerOwns, refreshOptions, slotReply } from "../lib/roles";

export function CustomerView({state, events, mock, refresh}: {
  state: ShopState; events: FeedEvent[]; mock: boolean; refresh: () => void;
}) {
  const [customer, setCustomer] = useState("C1"), [text, setText] = useState("");
  const [busy,setBusy] = useState(false), [status,setStatus] = useState("");
  const [cancelId, setCancelId] = useState<string | null>(null);
  const [sent,setSent] = useState<{text:string;thread:string;customer:string}[]>([]);
  const offers = Object.values(state.offers).filter(o => customerOwns(state,o.job_id,customer));
  const send = async (body: unknown) => {
    setBusy(true);
    try {
      await mutate("/api/comms/inbound","POST",body,mock);
      setStatus("Request queued. Your manager may need to approve it before the schedule changes.");
      refresh(); return true;
    } catch(error) {
      setStatus((error instanceof Error ? error.message : "Request failed.") +
        " Refresh the latest status before retrying. A stale offer cannot be booked.");
      refresh(); return false;
    } finally {setBusy(false);}
  };
  const choose = (offer: Offer, option: number | "next_day") =>
    send(slotReply(state,offer,option,customer));
  const messages = state.messages.filter(m => customerMessage(state,m,customer));
  const updates = events.filter(e => e.type === "CUSTOMER_MESSAGE" && customerMessage(state,e.payload,customer));
  const remint = async (jobId: string) => {
    setBusy(true);
    try { await refreshOptions(jobId,customer,mock); setStatus("Options refreshed."); refresh(); }
    catch(error) { setStatus(error instanceof Error ? error.message : "Cannot refresh options"); refresh(); }
    finally { setBusy(false); }
  };
  return <section className="panel role-view customer-view"><div className="panel-heading"><div><p className="eyebrow">CUSTOMER CARE</p><h2>Your service visit</h2></div>
    <label className="identity-field"><span>Demo customer ID</span><input aria-label="Customer ID" value={customer} maxLength={100} onChange={e => {setCustomer(e.target.value);setSent([]);setStatus("");setText("");}}/></label></div>
    {mock && <p className="notice">Demo mode: chat and slot replies are disabled.</p>}
    <div className="role-grid"><section className="role-subcard"><p className="eyebrow">SERVICE INTAKE</p><h3>Talk to the service team</h3>
      <div className="chat-log" role="log" aria-live="polite">
        {sent.filter(s=>s.customer===customer).map(s => <p className="chat-bubble" key={s.thread}><strong>You</strong><br/>{s.text}<small>Sent · awaiting dispatch</small></p>)}
        {messages.map((m,i) => <div className="chat-bubble incoming" key={i}><strong>{String(m.job_id ?? "Service update")}</strong>
          <p>{String(m.text ?? m.message ?? (m.notice ? "Manager follow-up is available." : "Same-day options are available below."))}</p></div>)}
        {updates.map(e => <p key={e.id} className="chat-bubble incoming">{String(e.payload.text ?? e.payload.message ?? e.payload.status ?? "Service update received")}</p>)}
        {!sent.length && !messages.length && <p className="muted">Describe the symptoms. Safety-critical requests are prioritized.</p>}
      </div>
      <form className="chat-composer" onSubmit={async e => {e.preventDefault();const thread="chat-"+crypto.randomUUID();
        const content=text.trim();if(!content || !customer.trim())return;
        if(await send({channel:"chat",thread_id:thread,customer_id:customer.trim(),text:content,event_tick:state.now_tick})){
          setSent(items=>[...items,{text:content,thread,customer}]);setText("");
        }}}>
        <label htmlFor="customer-text">Symptoms or service request</label>
        <textarea id="customer-text" required maxLength={4000} value={text} onChange={e=>setText(e.target.value)} placeholder="My engine is overheating and smoking, pulling in now."/>
        <button className="role-primary" disabled={mock || busy || !customer.trim()}>Send request</button>
      </form>
      {status && <p role="status" className="control-result">{status}</p>}
    </section><div className="customer-status"><section className="role-subcard"><h3>Your repair orders</h3>
      {!state.jobs.some(j => state.customers[j.id]?.customer_id === customer) && <div className="role-empty"><strong>No repair orders yet</strong><p>Send a service request to start your visit.</p></div>}
      {state.jobs.filter(j => state.customers[j.id]?.customer_id === customer).map(j => {
        const a=scheduleOf(state)?.assignments.find(a=>a.job_id===j.id);
        return <article className="role-card" key={j.id}><strong>{j.id}</strong><p>{j.skills.join(", ")} · {state.deferred[j.id] ? "Queued for manager follow-up" : j.status}</p>
          <p>{a ? `${clock(a.start_tick)}–${clock(a.end_tick)} · ${a.bay_id}` : "Awaiting a same-day slot"}</p>
          {(j.status === "pending" || j.status === "awaiting_slot") && <div className="approval-actions">
            <button disabled={mock || busy} onClick={()=>void remint(j.id)}>Reschedule</button>
            {cancelId !== j.id ? <button disabled={mock || busy} onClick={()=>setCancelId(j.id)}>Cancel booking</button> :
              <div role="alert"><p>Cancel this booking and release its slot?</p><button disabled={mock || busy} onClick={async()=>{
                setBusy(true);try{await cancelBooking(j.id,customer,mock);setStatus("Booking canceled.");setCancelId(null);refresh();}
                catch(error){setStatus(error instanceof Error?error.message:"Cancellation failed");refresh();}
                finally{setBusy(false);}
              }}>Confirm cancellation</button><button onClick={()=>setCancelId(null)}>Keep booking</button></div>}
          </div>}</article>;
      })}
      </section><section className="role-subcard"><h3>Reschedule options</h3>
      {!offers.length && <div className="role-empty"><strong>No open offers</strong><p>Click Reschedule on a pending repair order above to see available options.</p></div>}
      {offers.map(o => <article className="role-card" key={o.job_id}><strong>{o.job_id}</strong>
        <p>{o.state_version === state.state_version ? "Choose one available option" : "Offer is stale. Ask the manager for refreshed availability."}</p>
        {o.state_version !== state.state_version && <button disabled={mock || busy} onClick={()=>void remint(o.job_id)}>Refresh options</button>}
        <div className="slot-chips">{o.slots.map(s => <button key={s.option} disabled={mock || busy || o.state_version !== state.state_version}
          onClick={()=>void choose(o,s.option)}>Option {s.option} · {clock(s.start_tick)}–{clock(s.end_tick)}<small>{s.bay_id} / {s.tech_id}</small></button>)}
          {o.next_day_option && <button disabled={mock || busy || o.state_version !== state.state_version} onClick={()=>void choose(o,"next_day")}>Next-day queue<small>Manager follow-up, not a booking</small></button>}
        </div>
        {o.notice && <p className="notice">{o.slots.length} same-day choices available. Manager follow-up is required; no next-day time has been booked.</p>}
      </article>)}
    </section></div></div></section>;
}
