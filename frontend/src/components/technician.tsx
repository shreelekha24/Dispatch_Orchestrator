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
    <label className="identity-field"><span>Technician</span><select aria-label="Technician" value={tech.id} onChange={e=>setId(e.target.value)}>{state.technicians.map(t=><option key={t.id}>{t.id}</option>)}</select></label></div>
    {mock && <p className="notice">Demo mode: technician actions are disabled.</p>}
    <div className="tech-profile"><div className="tech-identity"><strong>{tech.id}</strong><span className={"shift-badge " + (tech.absent ? "absent" : "")}>{tech.absent?"Absent":"On shift"}</span></div>
      <div className="metadata-chips"><span>Shift <b>{clock(tech.shift_start)}–{clock(tech.shift_end)}</b></span><span>Duration multiplier <b>{tech.efficiency_percent}%</b></span>
      <span>Lunch <b>{plan?.tech_lunches.filter(l=>l.tech_id===tech.id).map(l=>`${clock(l.start_tick)}–${clock(l.end_tick)}`).join(", ") || "Not scheduled"}</b></span></div>
      <div className="skill-pills" aria-label="Technician skills">{tech.skills.map(skill=><span key={skill}>{skill}</span>)}</div>
      <div className="action-clock"><label htmlFor="tech-action-tick">Action time <small>5-minute ticks from 08:00</small></label><div className="action-clock-control">
        <input id="tech-action-tick" type="number" aria-label="Action tick" min={state.now_tick} max={state.close_tick} value={time}
          onChange={e=>setTick(Math.min(state.close_tick,Math.max(state.now_tick,Number(e.target.value))))}/>
        <output htmlFor="tech-action-tick">{clock(time)}</output></div><p>Changing this field alone does not advance the shop clock.</p></div>
    </div>
    {status && <p className="notice" role="status">{status}</p>}
    <div className="tech-cards">{cards.map((a,index)=>{
      const job=state.jobs.find(j=>j.id===a.job_id);if(!job)return null;
      const completionTooEarly=job.locked !== null && time <= job.locked.start_tick;
      return <article className={"role-card tech-job tier-"+job.tier+" "+job.status} key={job.id}>
        <span className="eyebrow">{job.status==="in_progress"?"CURRENT JOB":index===0?"FIRST ASSIGNMENT":"SCHEDULED"}</span>
        <div className="job-card-heading"><h3>{job.id}</h3><span className="bay-chip">{a.bay_id}</span></div>
        <p className="job-time">{clock(a.start_tick)}–{clock(a.end_tick)}</p>
        <div className="skill-pills">{job.skills.map(skill=><span key={skill}>{skill}</span>)}</div><p className="job-status">{job.tier} · {job.status.replaceAll("_"," ")}</p>
        <div className="approval-actions tech-actions">
          <button className={job.status==="pending" ? "role-primary" : ""} disabled={mock||busy||state.solving||tech.absent||job.status!=="pending"||time<job.ready_tick}
            onClick={()=>void run("START",job)}>Start</button>
          <button className="role-warning" disabled={mock||busy||state.solving||job.status!=="in_progress"} onClick={()=>void run("JOB_OVERRUN",job)}>+30m</button>
          <button className={job.status==="in_progress" ? "role-primary" : ""} disabled={mock||busy||state.solving||job.status!=="in_progress"||completionTooEarly} onClick={()=>void run("COMPLETE",job)}>Complete</button>
        </div>{completionTooEarly && job.status==="in_progress" && <small>Choose a completion time at least one tick after start.</small>}
      </article>;
    })}</div>{!cards.length && <p className="muted">No assigned jobs for this technician.</p>}
  </section>;
}
