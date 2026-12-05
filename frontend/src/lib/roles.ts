import type { Job, Offer, ShopState } from "./contracts.ts";

export function slotReply(state: ShopState, offer: Offer, option: number | "next_day", customer: string) {
  const owner = state.customers[offer.job_id];
  return { channel: "chat", thread_id: owner?.thread_id ?? "slot-" + offer.job_id,
    customer_id: owner?.customer_id ?? customer, text: option === "next_day" ? "next_day" : `Option ${option}`,
    job_id: offer.job_id, option, offer_version: offer.state_version };
}
export function technicianRequest(action: "START" | "COMPLETE" | "JOB_OVERRUN", job: Job, tech: string, tick: number) {
  return action === "JOB_OVERRUN" ?
    {path:"/api/events/chaos",body:{type:"JOB_OVERRUN",job_id:job.id,tech_id:tech,
      bay_id:null,event_tick:tick,delay_minutes:30,can_move:true,oem_backorder:false}} :
    {path:"/api/tech/action",body:{action,job_id:job.id,tech_id:tech,event_tick:tick}};
}
export function customerOwns(state: ShopState, jobId: string, customer: string) {
  return !state.customers[jobId] || state.customers[jobId].customer_id === customer;
}
