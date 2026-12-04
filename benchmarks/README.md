# Paired dealership benchmark

Run from the repository root after installing `backend/requirements.txt`:

```sh
make bench
```

On Windows without an activated virtual environment, use
`.venv/Scripts/make.exe bench`. The default runs seeds **1001–1100**, with four
independent day workers (or fewer on a smaller machine). Each CP-SAT call still
uses one solver worker, a 0.5-second initial budget, and the existing retry policy.
For a serial run, use `make bench BENCH_ARGS="--workers 1"`. A quick smoke run is
`make bench BENCH_ARGS="--days 2 --workers 1 --output .venv/benchmark-smoke"`.

The runner prints progress after each paired day and all required metrics at the
end. It writes [summary.json](output/summary.json) and [results.csv](output/results.csv).
The CSV has one row per seed/policy, including denominators and failure counts.
JSON contains pooled statistics, every planner timing sample, source checksums,
scenario fingerprints, library versions and the generator's fixed configuration.
No historical result or target number is used to generate workloads or select runs.

## Experiment and information available to policies

[scenarios.py](scenarios.py) draws each scenario once using a local seeded RNG.
The same immutable object is passed to all three policies, whose evaluation order
rotates by seed. No policy consumes random numbers. All 20–24 prebooked jobs are
known at opening; 2–4 walk-ins become known only on arrival. No-show and parts
notifications are revealed only at their event times. True duration is private
execution state, never a field in the planning snapshot.

The synthetic service catalog is fixed in source and includes lube, brakes,
suspension, transmission, engine and EV work. It is not a trained duration model
or real dealership dataset. Where the SSOT gives no distribution, these explicit
engineering assumptions apply:

- 40% of bookings are waiters; their arrivals are uniform over ticks 0–60. Drop-offs
  arrive at opening. Walk-ins arrive uniformly over ticks 12–84.
- Prebooked no-shows have independent probability 12%; walk-ins already present
  are not sampled as no-shows.
- Parts-delay incidence is 20% per RO. Conditional on delay, 75% use a sister store
  with uniform 60–120 minute ETA and 25% are OEM backorders of at least 24 hours.
  Notifications occur 30 minutes before booked arrival, clipped at opening, or at
  walk-in arrival. Coincident walk-in/parts events are applied together before dispatch.
- Actual baseline work is `ceil(P80 * lognormal(mu, sigma))`, with sigma 0.25 and
  mu `-0.8416212336 * 0.25`. The continuous distribution has 20% of its mass above
  P80. Efficiency scaling and tick rounding are shared by all policies.
- Each day independently has a 25% chance of a 60-minute block on a uniformly
  selected bay (start tick 24–84), and a 15% chance of technician absence (start
  tick 36–72). Resources and events are selected before any policy executes.

## Shared execution and policy distinctions

[simulation.py](simulation.py) advances on a five-minute clock. All policies use
the same physical-availability guard: a job can start only when its technician
and bay are actually free, required parts have arrived, the technician is present,
skills/equipment match, and its predicted interval respects known blocks, shifts
and lunches. Overruns are revealed when predicted completion passes; the running
reservation extends by 30 minutes, clipped at close. Early completion releases
both resources immediately. The dispatch guard does not use hidden true duration
to decide which pending job should start.

- **Static:** build the morning calendar with the same greedy initializer, then
  preserve its reservations. Late work waits for its original resources. Future
  no-shows leave reserved gaps; existing jobs are never reassigned to fill them.
  Walk-ins may append into gaps unused by the original calendar, without moving
  other bookings. This is a frozen calendar with conservative walk-in admission.
- **Greedy:** re-run the existing first-fit greedy scheduler at observed changes.
- **CP-SAT:** re-run the existing optimizer at those same kinds of observed changes.
  Completions/overruns occur at policy-dependent times because execution differs;
  the exogenous event stream and latent work requirements remain identical.

Every new reactive plan passes `validate_schedule()` before dispatch. A failed or
invalid proposal is rejected and reported, not counted as a committed valid plan.
Existing active work continues and planning is retried at the next state change.
Static walk-in admission preserves calendar occupancy; every resulting execution
passes the same start guard and final independent physical-ledger audit.

**External interruption assumption:** when a physical block or absence interrupts
active work, an explicit simulated safety intervention parks the vehicle outside
service bays, records the elapsed work segment, and returns remaining work to the
queue. Parking has no added labor cost in this model. This intervention is common
to every policy and counted separately; it is not solver-authorized preemption.
At closing, unfinished work is paused, never booked as completed revenue. Completed
segments are immutable historical intervals, while RO completion is a separate fact.

Lunch windows can widen and a lunch can be missed under the documented relaxation
policy. Missed lunches are reported separately. Once lunch starts, it is fixed in
all future snapshots; planners cannot invent a lunch earlier than the current clock.

## Metrics and verification

- Completions/revenue count only jobs whose sampled work really finished by close.
- Waiter, urgent, and combined SLA use all showing customers as denominators.
  OEM, deferred and unfinished jobs are misses. No-shows are excluded. Empty
  denominators are `null`/blank rather than a fabricated 100%.
- Tardiness is averaged only over completed ROs and is subject to survivorship bias.
- Productive utilization includes labor on partial jobs. Its denominator is present
  shift time, excluding actually taken lunch time and time after absence.
- Churn counts changes between published pending assignments: at least 15 minutes
  in start time or a technician change. Newly inserted/removed jobs and execution
  delays are not moves. Static calendar churn is consequently zero.
- Hard violations come from an independent audit of realized work segments, including
  skill/equipment, parts readiness, shifts, overlap, blocks, absence and sufficient
  actual work before completion. This checks physical execution, not just solver plans.
- Latency is pooled across individual planner invocations (seed, optimization,
  coloring/repair and validation). P95 is nearest-rank; it is not the mean of daily
  P95 values. Static timings cover its morning plan, not every dispatch-loop tick.

Run `python -m pytest backend/tests/test_benchmark.py` for pairing, guard,
interruption, metric and export tests. The JSON separately records whether CP-SAT
matches/beats greedy on revenue and throughput. The command exits nonzero for
CP-SAT hard violations, but still writes the real results when greedy wins a metric.
Time-limited optimization and OS contention can change schedules across machines;
fixed seeds guarantee identical inputs, not bit-for-bit timing or solver results.
