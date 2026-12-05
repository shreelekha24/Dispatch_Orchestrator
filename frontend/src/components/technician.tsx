"use client";
import { useState } from "react";
import type { Job, ShopState } from "../lib/contracts";
import { clock, scheduleOf } from "../lib/state";
import { mutate } from "../lib/controls";
import { technicianRequest } from "../lib/roles";

export function TechnicianView({state,mock,refresh}: {state:ShopState;mock:boolean;refresh:()=>void}) {
  const [id,setId]=useState("T1"),[tick,setTick]=useState<number|null>(null);
  const [busy,setBusy]=useState(false),[status,setStatus]=useState("");
  const tech=state.technicians.find(t=>t.id===id) ?? state.technicians[0];
  const time=Math.max(state.now_tick,tick ?? state.now_tick);
  const plan=scheduleOf(state);
  const cards=(plan?.assignments ?? []).filter(a=>a.tech_id===tech?.id).sort((a,b)=>a.start_tick-b.start_tick);
  const run=async(action:"START"|"COMPLETE"|"JOB_OVERRUN",job:Job)=>{
    const request=technicianRequest(action,job,tech.id,time);
    setBusy(true);
    try {await mutate(request.path,"POST",request.body,mock);setStatus("Action queued. Review Manager approvals if the plan needs authorization.");refresh();}
    catch(error){setStatus(error instanceof Error?error.message:"Action failed");refresh();}
    finally{setBusy(false);}
  };
  if(!tech)return <section className="panel role-view">No technicians loaded.</section>;
  return <section className="panel role-view"><div className="panel-heading"><div><p className="eyebrow">TECHNICIAN WORKSPACE</p><h2>My workday</h2></div>
    <label>Technician<select aria-label="Technician" value={tech.id} onChange={e=>setId(e.target.value)}>{state.technicians.map(t=><option key={t.id}>{t.id}</option>)}</select></label></div>
    {mock && <p className="notice">Demo mode: technician actions are disabled.</p>}
    <div className="tech-profile"><strong>{tech.id} · {tech.absent?"Absent":"On shift"}</strong>
      <p>{clock(tech.shift_start)}–{clock(tech.shift_end)} · Duration multiplier {tech.efficiency_percent}%</p><p>{tech.skills.join(" · ")}</p>
      <p>Lunch: {plan?.tech_lunches.filter(l=>l.tech_id===tech.id).map(l=>`${clock(l.start_tick)}–${clock(l.end_tick)}`).join(", ") || "No scheduled lunch"}</p>
      <label>Action time (5-minute ticks from 08:00)
        <input type="number" aria-label="Action tick" min={state.now_tick} max={state.close_tick} value={time}
          onChange={e=>setTick(Math.min(state.close_tick,Math.max(state.now_tick,Number(e.target.value))))}/>
      </label><p>Action time: {clock(time)}. Changing this field alone does not advance the shop clock.</p>
    </div>
    {status && <p className="notice" role="status">{status}</p>}
    <div className="tech-cards">{cards.map((a,index)=>{
      const job=state.jobs.find(j=>j.id===a.job_id);if(!job)return null;
      const completionTooEarly=job.locked !== null && time <= job.locked.start_tick;
      return <article className={"role-card "+job.status} key={job.id}>
        <span className="eyebrow">{job.status==="in_progress"?"CURRENT JOB":index===0?"FIRST ASSIGNMENT":"SCHEDULED"}</span>
        <h3>{job.id}</h3><p>{job.skills.join(", ")} · {job.tier} · {job.status}</p>
        <p>{clock(a.start_tick)}–{clock(a.end_tick)} · {a.bay_id}</p>
        <div className="approval-actions">
          <button disabled={mock||busy||state.solving||tech.absent||job.status!=="pending"||time<job.ready_tick}
            onClick={()=>void run("START",job)}>Start</button>
          <button disabled={mock||busy||state.solving||job.status!=="in_progress"} onClick={()=>void run("JOB_OVERRUN",job)}>+30m</button>
          <button disabled={mock||busy||state.solving||job.status!=="in_progress"||completionTooEarly} onClick={()=>void run("COMPLETE",job)}>Complete</button>
        </div>{completionTooEarly && job.status==="in_progress" && <small>Choose a completion time at least one tick after start.</small>}
      </article>;
    })}</div>{!cards.length && <p className="muted">No assigned jobs for this technician.</p>}
  </section>;
}
