---
name: spacetraders-ops
description: Check on our two SpaceTraders agents, GOBBLICIDE and BLOODWATTLE — profit and loss, credits, competitors and leaderboard, one ship or system, fleet status, where hauler time goes, why trips were bad, logs, and open problems. Use whenever the user asks about the agents, the fleet, a ship, GOBBLICIDE, BLOODWATTLE, BW, competitors, rivals, P&L, credits, trips, routes or the leaderboard.
version: 1.0.0
metadata:
  hermes:
    category: spacetraders
    tags: [spacetraders, monitoring, pnl, logs]
---

# SpaceTraders agent ops (read-only)

We run two SpaceTraders agents in Kubernetes, both the same Erlang agent
(`~/spacetraders-erlang`) on separate tokens, IPs and policy sets:

| Name | Callsign | Notes |
|------|----------|-------|
| **erl** | GOBBLICIDE  | Ships are GOBBLICIDE-<hex>. Detailed per-category P&L. |
| **bw**  | BLOODWATTLE | Ships are BLOODWATTLE-<hex>. Same views as erl; runs the alliance leaderboard collector. |

The **Python agent (TURKEYBOI, `py`) is retired** (scaled to zero): it is NOT
one of our agents. Never answer from `py` views or `pnl py`; they are down. For
competitors use `rivals`, never `py api/fleet/competitors`.

Everything goes through the helper script, which talks to a read-only
gateway. **You cannot change, pause, or command either agent** — there is no
write path, by design. If the user asks you to act on the fleet, say so and
tell them to use the agent's dashboard or `kubectl` themselves.

## The helper

```
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st.py <command>
```

| Command | What it gives you |
|---------|-------------------|
| `summary` | **Start here.** Both agents (GOBBLICIDE, BLOODWATTLE): credits, ships, net P&L over 1h / 24h / since reset, leaderboard position, reset clock. |
| `pnl erl` / `pnl bw` | P&L by category (trade sales/buys, hulls, fuel, contracts, …) for the last hour, day, and since reset. |
| `leaderboard` | Top agents by credits and by charts, where ours would rank, next server reset. |
| `logs erl\|bw [--minutes N] [--grep TOKEN] [--limit N]` | Recent log lines, newest last. `--grep` takes one token of letters, digits, `._:-` (no spaces), e.g. a ship symbol, `ERROR`, `WARNING`. Defaults: 15 minutes, 100 lines; max 500 lines. |
| `ship GOBBLICIDE-1D6` | **One ship, console view:** location, nav status, fuel, cargo with what it paid, its current job step by step (done steps timed, ▶ the current one, what it is waiting on and for how long), predicted end vs now. Works for GOBBLICIDE-* and BLOODWATTLE-*. |
| `system X1-AB12 [erl\|bw]` | Our ships in one system: each one's location, status, fuel, cargo, order and current step. |
| `fleet [erl\|bw]` | Fleet status: roles, nav status, idle ships (no order), a table by frame (count, in transit, on cooldown, idle, cargo), ships by claim (who owns them), orders running. |
| `rivals [--by gate] [-n 30]` | Competitors board for this reset (our own leaderboard collection): credits, ships, gate progress, credits per ship, net credit change over the last hour and per hour over 24 h. |
| `erl <view>` / `bw <view>` | One raw agent dashboard view, truncated. Useful views: `state`, `clock`, `pnl`, `capital`, `budget`, `limiter`, `contracts`, `ticks`, `gate`, `charting`, `intent`. Avoid `all`, `universe`, `markets`, `ships`: they are huge. |

## Problems (both agents)

```
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_problems.py report
```

Each agent (GOBBLICIDE and BLOODWATTLE) runs its own problem detector; this
prints every open finding with a hint and a replay link. Use it for "is anything
wrong", "any problems", "why is profit down". An hourly cron job
(`st-problems`) already messages the user when a finding appears, gets worse,
or clears, so don't repeat findings they were just sent unless asked.

Finding keys: `planner_failing` and `no_orders` (CRIT: the agent is not
deciding), `never_read` (markets nobody has priced), `repeated_failure` (an
order loop), `thin_trades` and `margin_collapse` (trade drying up),
`gate_starved`, `idle_haulers`, `typeless_listings`, `recorder`, `db_down`.

## Trip autopsy (credits per API call)

```
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py report   # last 24 h
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py week     # last 7 days
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py time     # where order time went, 24 h
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py show GOBBLICIDE-1D6    # one ship, steps timed
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py show worst 3 bw        # worst rounds, full timelines
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py show time_miss 3       # worst rounds with a tag
```

Every order since 2026-12-09 records each step timed: its own time, how much of
that it **queued for the rate limiter**, the flight or cooldown that followed
(mode, fuel), and idle gaps between steps; each order also shows "took X vs
predicted Y". Use `time` for "where does our time go", "why are haulers slow",
"how long do market reads take"; `show <ship>` for "what is SHIP doing / why was
its trip bad"; `show <tag>` to see examples of a pattern. Agent tags include
`time_miss` (order > 2x its predicted time), `drift` (a DRIFT leg) and
`slow_wakes` (> 20 % of a round idle between steps). Quote the step lines; do
not paste whole timelines unless asked.

Both agents split their haulers' work into cargo rounds (empty hold to empty
hold) and rank them by net credits per API call (`/live/trips`). A nightly job
(`st-trip-autopsy`) has the model sort the worst rounds into one reason each:
`sold_into_dent`, `bought_high`, `plan_miss`, `failed_order`, `empty_leg`,
`ping_pong`, `antimatter`, `thin_by_design`, `time_sink`, `other`. Use it for "where are
we wasting calls", "why was that trip bad", "what is costing us money". The
report reads stored verdicts and never calls the model. The "Not on the list"
lines are patterns the model named that no category covers: those are the
interesting ones.

## Why haulers are idle

```
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py idle        # both agents
python3 /opt/data/skills/spacetraders/spacetraders-ops/scripts/st_trip_autopsy.py idle bw
```

The agent logs a reason for every idle hauler: why it has **no trade where it
is** (`brake_margin` under the frozen-market margin bar, `jump_cost`,
`own_impact`, `lanes_resting`, `no_spread`, `contested`, ...) and why it is **not
moving elsewhere** (`not_worth_trip`, `just_moved`, `queued`, `nothing_known`, ...).
"On an outdated answer" means it is waiting on a search made before a setting or
the market regime changed. These codes are facts, so report them as the cause.
The nightly job also has the model sort the longest idle spells into
`outdated_no`, `bar_too_high`, `search_gap`, `drained_area`, `jump_cost`,
`crowded`, `no_information`, `stuck`, `other`: that is a judgement, so say
"Qwen's read" when quoting it. `ship SHIP` shows the reason for one idle ship.

## How to answer

- Run `summary` first for any "how are we doing" question; only drill down if asked.
- "What is SHIP doing", "where is SHIP", "why is SHIP stuck" -> `ship SHIP`; then `st_trip_autopsy.py show SHIP` for its recent rounds.
- "Why are haulers idle", "why is SHIP doing nothing", "ships with no route" -> `st_trip_autopsy.py idle`, or `ship SHIP` for one.
- "How many haulers are idle", "fleet status" -> `fleet`; "who is beating us", "competitors" -> `rivals`.
- Console output is already formatted: show it as a code block, trimmed to what was asked.
- Report credits with thousands separators and say whether P&L is up or down.
- Erlang `net` includes capital spending (hulls); `operating` excludes it — mention both when hulls is large.
- Times from the script are already US Pacific.
- If a call fails, say which source is down (agent, logs, or public API) rather than guessing numbers.
