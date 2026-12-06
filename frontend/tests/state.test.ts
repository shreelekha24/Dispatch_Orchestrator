import test from "node:test";
import assert from "node:assert/strict";
import { customerMessage, refreshOptions } from "../src/lib/roles.ts";
import { threadBadge } from "../src/lib/controls.ts";
import { groupApprovalThreads } from "../src/lib/controls.ts";
import type { Thread } from "../src/lib/contracts.ts";
import { slotReply, technicianRequest, customerOwns } from "../src/lib/roles.ts";
import { chaosPayload, decisionPayload, isStale, mutate, MutationError, presets } from "../src/lib/controls.ts";
import { readFileSync } from "node:fs";
import { decodeState, mergeBoard, mergeSnapshot, metrics, scheduleOf, interval, clock, decodeEvent, eventVersion, eventDetail } from "../src/lib/state.ts";

const fixture = decodeState(JSON.parse(readFileSync(new URL("../src/lib/mock-state.json", import.meta.url), "utf8")));

test("customer scoping excludes other customers and unowned seed records", () => {
  const state={...fixture,customers:{"owned":{customer_id:"c1",thread_id:"t",channel:"chat",p50_ticks:2,p80_ticks:3,parts:[]}}};
  assert.equal(customerOwns(state,"unknown","c1"),false);
  assert.equal(customerMessage(state,{job_id:"owned"},"c1"),true);
  assert.equal(customerMessage(state,{job_id:"owned",customer_id:"c2"},"c1"),false);
  assert.equal(customerMessage(state,{customer_id:"c2",text:"private"},"c1"),false);
  assert.equal(customerMessage(state,{text:"unscoped"},"c1"),false);
});
test("reschedule and refresh use the customer-owned options endpoint", async () => {
  const original=globalThis.fetch;
  let url="", body="";
  globalThis.fetch=async (input,init)=>{url=String(input);body=String(init?.body);return new Response(JSON.stringify({slots:[],offer_version:3}),{status:200});};
  try {
    const result=await refreshOptions("RO-1","c1",false);
    assert.equal(url,"/api/customer/orders/RO-1/reschedule-options");
    assert.deepEqual(JSON.parse(body),{customer_id:"c1"});
    assert.equal(result.offer_version,3);
  } finally {globalThis.fetch=original;}
});

test("terminal decisions outrank v1 to v2 staleness and remain in history", () => {
  const threads: Record<string, Thread> = {
    "approval-1": {status:"committed",base_version:1},
    "approval-2": {status:"pending",base_version:1},
    "approval-3": {status:"rejected",base_version:1},
    "approval-4": {status:"pending",base_version:2},
    "approval-5": {status:"approved",base_version:1},
  };
  assert.equal(threadBadge(threads["approval-1"],2,true).label,"APPROVED");
  assert.equal(threadBadge(threads["approval-2"],2).label,"STALE / SUPERSEDED");
  assert.equal(threadBadge(threads["approval-3"],20,true).label,"REJECTED");
  assert.equal(threadBadge(threads["approval-5"],20).label,"APPROVED");
  assert.equal(isStale(threads["approval-1"],2),false);
  assert.equal(isStale(threads["approval-2"],2),true);
  assert.deepEqual(groupApprovalThreads(threads,2).active.map(([id])=>id),["approval-4"]);
  assert.equal(groupApprovalThreads(threads,2).past.length,4);
});
test("an edited replacement is approved only after commit", () => {
  assert.equal(threadBadge({status:"superseded",base_version:1},2).label,"STALE / SUPERSEDED");
  assert.equal(threadBadge({status:"committed",base_version:1},2).label,"APPROVED");
  assert.equal(threadBadge({status:"failed",base_version:1},2).label,"FAILED");
});

test("fourteen old approvals cannot bury current pending threads", () => {
  const threads: Record<string, Thread> = {};
  for (let i = 1; i <= 14; i++) threads["approval-" + i] = {
    status: i % 2 ? "stale" : "committed", base_version: 0,
  };
  threads["approval-16"] = {status:"pending",base_version:5};
  threads["approval-15"] = {status:"pending",base_version:5};
  threads["approval-17"] = {status:"pending",base_version:4};
  const result = groupApprovalThreads(threads,5);
  assert.deepEqual(result.active.map(([id]) => id),["approval-16","approval-15"]);
  assert.deepEqual(result.past.slice(0,3).map(([id]) => id),["approval-17","approval-14","approval-13"]);
  assert.equal(result.past.length,15);
  assert.equal(threads["approval-17"].status,"pending");
});
test("thread grouping handles empty and nonnumeric fixture IDs", () => {
  assert.deepEqual(groupApprovalThreads({},0),{active:[],past:[]});
  const result=groupApprovalThreads({
    first:{status:"pending",base_version:0},second:{status:"pending",base_version:0},
  },0);
  assert.deepEqual(result.active.map(([id])=>id),["second","first"]);
});

test("slot chips carry exact job, option and offer version", () => {
  const offer = Object.values(fixture.offers)[0];
  const reply = slotReply(fixture,offer,2,"C1");
  assert.equal(reply.job_id,offer.job_id);
  assert.equal(reply.offer_version,offer.state_version);
  assert.equal(reply.option,2);
  assert.equal(reply.text,"Option 2");
  assert.equal(slotReply(fixture,offer,"next_day","C1").option,"next_day");
});
test("technician actions use existing exact endpoint contracts", () => {
  const job=fixture.jobs[0];
  assert.deepEqual(technicianRequest("START",job,"T5",30),{
    path:"/api/tech/action",body:{action:"START",job_id:job.id,tech_id:"T5",event_tick:30}});
  assert.equal(technicianRequest("JOB_OVERRUN",job,"T5",30).path,"/api/events/chaos");
  assert.equal(technicianRequest("JOB_OVERRUN",job,"T5",30).body.delay_minutes,30);
  assert.equal(technicianRequest("COMPLETE",job,"T5",31).body.event_tick,31);
});
test("customer ownership isolates registered repair orders", () => {
  const state={...fixture,customers:{...fixture.customers,"RO-test":{
    customer_id:"C2",thread_id:"t",channel:"chat",p50_ticks:4,p80_ticks:6,parts:[]}}};
  assert.equal(customerOwns(state,"RO-test","C1"),false);
  assert.equal(customerOwns(state,"RO-test","C2"),true);
});

test("pure approvals omit all edit fields", () => {
  assert.deepEqual(decisionPayload("approve"), {decision:"approve"});
  assert.deepEqual(decisionPayload("reject"), {decision:"reject"});
});
test("all chaos presets use current tick and null unused identifiers", () => {
  assert.equal(presets.length, 6);
  for (const p of presets) {
    const body = chaosPayload(p.type,fixture);
    assert.equal(body.event_tick,fixture.now_tick);
    if (p.type !== "TECH_ABSENT") assert.equal(body.tech_id,null);
    if (p.type !== "IOT_BAY_BLOCK") assert.equal(body.bay_id,null);
    if (p.type === "URGENT_WALK_IN") assert.equal(body.job_id,null);
  }
});
test("stale and superseded reviews cannot be approved", () => {
  assert.ok(isStale({status:"pending",base_version:1},2));
  assert.ok(isStale({status:"superseded",base_version:2},2));
  assert.equal(isStale({status:"pending",base_version:2},2),false);
});
test("mock mutation guard prevents requests", async () => {
  await assert.rejects(() => mutate("/api/shop/reset","POST",{},true),
    (e: unknown) => e instanceof MutationError && e.code === "MOCK_MODE");
});
test("monotonic reset replaces board without weakening version protection", () => {
  const changed = {...fixture,state_version:8,schedule:{...scheduleOf(fixture)!,state_version:8}};
  const reset = {...fixture,state_version:10,schedule:{...scheduleOf(fixture)!,state_version:10}};
  assert.equal(mergeBoard(changed,reset,8),reset);
  assert.equal(mergeBoard(reset,changed,10),reset);
});

test("agent events always have a useful summary", () => {
  assert.equal(eventDetail({ type: "AGENT_LOG", payload: { explanation: "No assignment changes." } }), "No assignment changes.");
  assert.equal(eventDetail({ type: "AGENT_LOG", payload: { node: "solve" } }), "solve");
  assert.equal(eventDetail({ type: "AGENT_LOG", payload: {} }), "agent log");
});

test("fixture keeps all eight bays, locks, lunches, blocks and approval", () => {
  assert.equal(fixture.bays.length, 8);
  assert.ok(fixture.jobs.some(j => j.locked !== null));
  assert.equal(scheduleOf(fixture)?.tech_lunches.length, 6);
  assert.ok(scheduleOf(fixture)?.bay_blocks.length);
  assert.equal(fixture.threads["approval-demo"].status, "pending");
});
test("late snapshots cannot rewind committed state", () => {
  const newest = { ...fixture, state_version: 10 };
  assert.equal(mergeSnapshot(newest, { ...fixture, state_version: 9 }), newest);
  assert.equal(mergeSnapshot(newest, { ...fixture, state_version: 11 }, 12), newest);
});
test("equal-version refresh updates approval metadata", () => {
  const incoming = { ...fixture, threads: {} };
  assert.equal(mergeSnapshot(fixture, incoming), incoming);
});
test("empty planning schedule is distinguishable so the client retains its last board", () => {
  assert.equal(scheduleOf({ ...fixture, solving: true, schedule: {} }), null);
  assert.ok(scheduleOf(fixture));
  assert.equal(mergeBoard(fixture, { ...fixture, state_version: 1, schedule: {} }), fixture);
  const newer = { ...fixture, state_version: 5, schedule: { ...scheduleOf(fixture)!, state_version: 5 } };
  assert.equal(mergeBoard(newer, { ...fixture, state_version: 6 }), newer);
});
test("tick geometry clips to horizon and never creates negative grid spans", () => {
  assert.equal(clock(0), "08:00");
  assert.equal(clock(30), "10:30");
  assert.equal(clock(108), "17:00");
  assert.deepEqual(interval(-3, 6, 108), { gridColumn: "1 / 7" });
  assert.deepEqual(interval(102, 120, 108), { gridColumn: "103 / 109" });
  assert.equal(interval(109, 120, 108), null);
});
test("KPIs derive scheduled revenue only from assigned jobs", () => {
  const plan = scheduleOf(fixture)!;
  const result = metrics(fixture, plan);
  assert.equal(result.scheduled, plan.assignments.length);
  assert.equal(result.unscheduled, plan.unscheduled_ids.length);
  assert.equal(result.pending, 1);
  assert.equal(result.revenue, fixture.jobs.filter(j => plan.assignments.some(a => a.job_id === j.id)).reduce((n,j) => n+j.revenue,0));
});
test("unversioned agent messages remain valid and notice:null slots are preserved", () => {
  assert.equal(eventVersion(decodeEvent('{"type":"AGENT_LOG","payload":{"node":"solve"}}')), null);
  const event = decodeEvent(JSON.stringify({ type: "CUSTOMER_MESSAGE", payload: fixture.messages[0] }));
  assert.equal(event.payload.notice, null);
  assert.ok(Array.isArray(event.payload.slots));
});
test("malformed data is rejected, not rendered", () => {
  assert.throws(() => decodeState({ state_version: 0 }));
  assert.throws(() => decodeState({ ...fixture, schedule: { assignments: [] } }));
  assert.throws(() => decodeEvent('{"type":"UNKNOWN","payload":{}}'));
});
