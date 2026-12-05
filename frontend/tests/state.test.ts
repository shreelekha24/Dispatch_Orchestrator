import test from "node:test";
import assert from "node:assert/strict";
import { chaosPayload, decisionPayload, isStale, mutate, MutationError, presets } from "../src/lib/controls.ts";
import { readFileSync } from "node:fs";
import { decodeState, mergeBoard, mergeSnapshot, metrics, scheduleOf, interval, clock, decodeEvent, eventVersion, eventDetail } from "../src/lib/state.ts";

const fixture = decodeState(JSON.parse(readFileSync(new URL("../src/lib/mock-state.json", import.meta.url), "utf8")));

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
