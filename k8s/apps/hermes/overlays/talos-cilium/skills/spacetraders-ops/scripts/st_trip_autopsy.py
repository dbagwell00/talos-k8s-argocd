#!/usr/bin/env python3
"""SpaceTraders trip autopsy: why our worst hauler rounds paid so little per API call.

Each agent publishes its cargo episodes (spacetraders-erlang `st_trips`,
`/live/trips`): one ship from empty hold to empty hold, with every order it
finished and every lot it bought or sold, net of antimatter and fuel, and the
API calls its orders made. The agent ranks them and tags the patterns it
already knows (sell_collapse, empty_leg, plan_miss, ...). This script takes
the worst ones it has not judged before, asks the local Qwen for the single
best reason from a FIXED list, keeps every verdict, and prints a digest:
credits lost by reason, the agent's own tags, and any pattern the model named
that is not on the list (those are the ones to turn into agent tags next).

  st_trip_autopsy.py check   judge new worst episodes, print the daily digest
                             (installed as st_trip_autopsy_check.py for cron)
  st_trip_autopsy.py report  the digest over the last 24 h, no model calls
  st_trip_autopsy.py week    the digest over the last 7 days, no model calls
  st_trip_autopsy.py time [erl|bw]        where the last 24 h of order time went
                                          (flights, limiter queue, cooldowns, idle gaps)
  st_trip_autopsy.py show SHIP [N]        one ship: its last N rounds (default 3) and
                                          last orders, every step timed
  st_trip_autopsy.py show worst [N] [erl|bw]   the N worst rounds (default 3)
  st_trip_autopsy.py show TAG [N] [erl|bw]     the N worst rounds with that agent tag
                                          (time_miss, drift, slow_wakes, empty_leg, ...)

  st_trip_autopsy.py idle [erl|bw]        why haulers are idle: now and over the last 24 h,
                                          with Qwen's verdicts on the longest idle spells

Idle haulers are judged the same way (agent `st_idle`, `/live/idle`). The agent
logs WHY each one has no order as two codes (why no trade here, why no move
elsewhere); those are facts. The model only says what KIND of problem a long
spell was, from a second fixed list.

The model is called directly (OpenAI-compatible vLLM), one short request per
episode, so it works from a script-only (`--no-agent`) cron job. With Qwen
down the job still prints the agents' own numbers and tags.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone

BASE = os.environ.get("ST_BASE", "http://st-readonly.hermes.svc.cluster.local:8080")
QWEN = os.environ.get("QWEN_BASE", "http://192.168.1.55:18020/v1")
HOME = os.environ.get("HERMES_HOME", "/opt/data")
DIR = os.path.join(HOME, "cron", "trip-autopsy")
VERDICTS = os.path.join(DIR, "verdicts.jsonl")
AGENTS = {"erl": "GOBBLICIDE", "bw": "BLOODWATTLE"}
PER_AGENT = int(os.environ.get("AUTOPSY_N", "40"))
BUDGET_S = int(os.environ.get("AUTOPSY_BUDGET_S", "900"))

CATEGORIES = {
    "sold_into_dent": "sale lots walked the price down: later lots sold far under the first (our own impact)",
    "bought_high": "purchase lots walked the price up, eating the margin",
    "plan_miss": "realized far under the predicted (+N) while lot prices look flat: the quote the plan used was stale or wrong",
    "failed_order": "an order failed (error shown) and the cargo was stranded, re-planned or disposed of",
    "empty_leg": "repositions, jumps and/or price reads BEFORE the first purchase: calls, time and antimatter spent with an empty hold",
    "ping_pong": "the ship went back through systems or waypoints it had just left (A -> B -> A) or re-did the same order, without trading in between",
    "antimatter": "jumps flown WITH cargo aboard (after the first purchase) ate most of the margin; jumps before the first purchase are empty_leg or ping_pong",
    "thin_by_design": "the plan itself predicted a small profit for the calls and time it costs; the planner accepted a thin trip",
    "time_sink": "orders took far longer than predicted: slow (DRIFT) flights, jump cooldowns, or long gaps between steps (late wake-ups, the rate limiter)",
    "other": "none of the above: name the pattern in `note`",
}

IDLE_VERDICTS = os.path.join(DIR, "idle-verdicts.jsonl")
IDLE_PER_AGENT = int(os.environ.get("AUTOPSY_IDLE_N", "20"))
IDLE_MIN_S = 900  # under 15 minutes idle is not worth a verdict

IDLE_CATEGORIES = {
    "outdated_no": "stale_no is true in a long segment: it sat waiting on an answer found under settings that had since changed. This beats every other category except search_gap",
    "bar_too_high": "local is brake_margin and the refused trade's net is 20000 or more: a rule refused real money. Under 20000 it is thin work: use drained_area",
    "search_gap": "a good trade or system existed and the search missed it (shortlist_missed, move_failed, queued for a long time)",
    "drained_area": "its own area was used up: no_spread, own_impact, lanes_resting, or brake_margin with a net under 20000, and no system in range worth the trip",
    "jump_cost": "there was work, but antimatter or distance ate the profit (jump_cost, too_long, not_worth_trip because of the trip)",
    "crowded": "our other ships had the trades (contested, outbid)",
    "no_information": "the agent did not know the prices or systems around it (no_prices, nothing_known)",
    "stuck": "it could not act: unreachable, has_cargo, not_roaming, benched, price_backoff",
    "other": "none of the above: name the pattern in `note`",
}

IDLE_SYSTEM = (
    "You audit one cargo hauler that sat idle (no order) in a space-trading game. The agent logged the idle "
    "spell in segments; each has a `local` code (why it had no trade from where it stood) and a `move` code "
    "(why it was not sent to another system), with the evidence. The codes are facts; do not second-guess "
    "them. Say what kind of problem the spell was, choosing the single best category, weighting the longest "
    "segments, using only the facts given. Categories:\n" + "\n".join(f"- {k}: {v}" for k, v in IDLE_CATEGORIES.items()) +
    "\nReply with JSON only: {\"category\": <one key>, \"secondary\": <key or null>, \"confidence\": <0-1>, "
    "\"evidence\": <one sentence quoting the codes and numbers that show it>, \"note\": <short phrase naming a "
    "pattern not in the list, or null>}"
)

SYSTEM = (
    "You audit one cargo hauler's episode in a space-trading game. An episode runs from the moment the hold "
    "was last empty, through purchases, until the hold is empty again; it includes every order the ship "
    "finished in that span (repositions, price reads, trades) and every lot it bought or sold. The episode "
    "did badly: low or negative credits per API call. Say WHY, choosing the single best category, using only "
    "the facts given. Categories:\n" + "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items()) +
    "\nReply with JSON only: {\"category\": <one key>, \"secondary\": <key or null>, \"confidence\": <0-1>, "
    "\"evidence\": <one sentence quoting the numbers that show it>, \"note\": <short phrase naming a pattern "
    "not in the list, or null>}"
)


def get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def hms(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%H:%M:%S")


def story(e):
    per = "call" if e.get("calls") is not None else "order step"
    n = e["calls"] if e.get("calls") is not None else e.get("steps", 0)
    lines = [f"ship {e['ship']}  net {e['net']:+,} credits  {n} {per}s  (net/{per} {e['net'] // max(1, n):+,})",
             f"revenue {e['rev']:,}  cost {e['cost']:,}  antimatter {e['antimatter']:,} ({e['jumps']} jumps)  "
             f"fuel {e['fuel']:,}",
             f"span {hms(e['t_start'])} -> {hms(e['t_end'])} UTC ({(e['t_end'] - e['t_start']) // 60000} min)",
             f"agent tags: {', '.join(e.get('tags', [])) or 'none'}", "",
             "timeline (orders as logged when they ended; lots as they happened):"]
    ev = []
    for o in e.get("orders", []):
        extra = f", {o['error']}" if o.get("error") else ""
        calls = f"; {o['calls']} calls" if o.get("calls") is not None else ""
        took = ""
        if o.get("span_s") is not None:
            took = f"; took {dur(o['span_s'] * 1000)}"
            if o.get("pred_s"):
                took += f" vs predicted {dur(o['pred_s'] * 1000)}"
        ev.append((o["t"], "ORDER", f"{o['label']}  [{o['outcome']}{extra}; {o['steps']} steps{calls}{took}]"))
        # The order's steps, timed (st_steps trace): listed under the ORDER line, which is logged when it ENDS.
        for i, st in enumerate(o.get("trace") or []):
            bits = [pretty_step(st.get("s", "?")), f"{dur(st.get('ms', 0))}"]
            if st.get("w"): bits.append(f"then {'flight' if st.get('mode') else 'wait'} {dur(st['w'])}")
            if st.get("mode"): bits.append(st["mode"])
            if st.get("fuel"): bits.append(f"fuel {st['fuel']}")
            if st.get("q", 0) >= 1000: bits.append(f"(queued {dur(st['q'])} for the rate limiter)")
            if st.get("gap", 0) >= 5000: bits.append(f"[{dur(st['gap'])} idle before]")
            if st.get("c"): bits.append(f"{st['c']} calls")
            if st.get("o") not in (None, "ok", "defer"): bits.append(st["o"])
            ev.append((st.get("t", o["t"]), "    step", "  ".join(bits)))
    for lot in e.get("lots", []):
        if lot["kind"] == "jump":
            ev.append((lot["t"], "  jump", f"-> {lot['waypoint']}  cost {lot['price']:,}"))
        else:
            ev.append((lot["t"], f"  {lot['kind']}", f"{lot['good']} x{lot['units']} @ {lot['price']:,} at {lot['waypoint']}"))
    ev.sort(key=lambda x: x[0])
    # A long round stays readable: its first and last 60 lines carry the story.
    rows = [f"{hms(t)} {k} {d}" for t, k, d in ev]
    if len(rows) > 200:
        rows = rows[:100] + [f"... {len(rows) - 200} lines ..."] + rows[-100:]
    return "\n".join(lines + rows)


def pretty_step(s):
    """`{jump,<<"X1-A-B">>}` (the agent's raw term) -> `jump X1-A-B`."""
    import re
    m = re.match(r'^\{(\w+),(.*)\}$', s or "")
    if not m:
        return s
    return m.group(1) + " " + " ".join(re.findall(r'<<"([^"]*)">>', m.group(2)) or [m.group(2)])


def dur(ms):
    s = int(ms) // 1000
    if s >= 3600: return f"{s // 3600}h{s % 3600 // 60:02d}m"
    if s >= 60: return f"{s // 60}m{s % 60:02d}s"
    return f"{s}s" if s else f"{int(ms)}ms"


def qwen_model(wait_s=300):
    """The model's id. The server answers 503 while it loads the model: wait for that, not for a dead host."""
    t0 = time.time()
    while True:
        try:
            return get(QWEN + "/models", timeout=15)["data"][0]["id"]
        except urllib.error.HTTPError as e:
            if e.code != 503 or time.time() - t0 > wait_s:
                raise
            time.sleep(10)


def ask(text, model, system=SYSTEM, categories=CATEGORIES):
    """One verdict. The server sometimes drops a request and reloads: wait for it, ask once more."""
    try:
        return ask_once(text, model, system, categories)
    except OSError:  # URLError, HTTPError, a reset connection
        return ask_once(text, qwen_model(), system, categories)


def ask_once(text, model, system, categories):
    body = {"model": model, "temperature": 0.1, "max_tokens": 600,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
            "response_format": {"type": "json_object"},
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(QWEN + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.load(r)
    v = json.loads(out["choices"][0]["message"]["content"])
    if v.get("category") not in categories:
        v = {**v, "note": v.get("note") or f"model said {v.get('category')!r}", "category": "other"}
    return v


def load(since_s, path=VERDICTS):
    out = []
    try:
        with open(path) as fh:
            for line in fh:
                try:
                    v = json.loads(line)
                except ValueError:
                    continue
                if v.get("judged", 0) >= since_s:
                    out.append(v)
    except FileNotFoundError:
        pass
    return out


def judge(docs):
    """Ask the model about every worst episode not judged before. Returns how many, or an error."""
    seen = {(v["agent"], v["ship"], v["t_end"]) for v in load(time.time() - 8 * 86400)}
    try:
        model = qwen_model()
    except Exception as e:
        return 0, f"Qwen unreachable ({type(e).__name__}); agent tags only"
    os.makedirs(DIR, exist_ok=True)
    n, t0 = 0, time.time()
    with open(VERDICTS, "a") as fh:
        for agent, d in docs.items():
            for e in d.get("worst", [])[:PER_AGENT]:
                key = (agent, e["ship"], e["t_end"])
                if key in seen:
                    continue
                if time.time() - t0 > BUDGET_S:
                    return n, f"stopped at the {BUDGET_S}s budget"
                try:
                    v = ask(story(e), model)
                except Exception as ex:
                    v = {"category": "error", "note": f"{type(ex).__name__}"}
                fh.write(json.dumps({"agent": agent, "ship": e["ship"], "t_end": e["t_end"],
                                     "net": e["net"], "calls": e.get("calls"), "steps": e.get("steps"),
                                     "tags": e.get("tags", []), "judged": time.time(), **v}) + "\n")
                fh.flush()
                n += 1
    return n, None


def idle_story(s):
    """One idle spell for the model: its segments, oldest first."""
    lines = [f"ship {s['ship']} idle {dur(s['seconds'] * 1000)} from {hms(s['start'])} UTC",
             f"next order: {s.get('next_order') or 'none yet'}", "", "segments:"]
    segs = s.get("segments", [])
    if len(segs) > 40:
        segs = segs[:20] + segs[-20:]
        lines.append("(the middle of a long list is left out)")
    for g in segs:
        lines.append(f"{hms(g['t'])} {dur(g['seconds'] * 1000):>7s} in {g['system']}  local={g['local']} move={g['move']}  "
                     + json.dumps(g.get("detail") or {}, separators=(",", ":"))[:700])
    return "\n".join(lines)


def judge_idle(docs):
    """The longest finished idle spells not judged before. Returns how many, or an error."""
    seen = {(v["agent"], v["ship"], v["start"]) for v in load(time.time() - 8 * 86400, IDLE_VERDICTS)}
    try:
        model = qwen_model()
    except Exception as e:
        return 0, f"Qwen unreachable ({type(e).__name__}); agent codes only"
    os.makedirs(DIR, exist_ok=True)
    n, t0 = 0, time.time()
    with open(IDLE_VERDICTS, "a") as fh:
        for agent, d in docs.items():
            done = [s for s in (d.get("last_24h") or {}).get("worst", [])
                    if s.get("next_order") and s["seconds"] >= IDLE_MIN_S]
            for s in done[:IDLE_PER_AGENT]:
                if (agent, s["ship"], s["start"]) in seen:
                    continue
                if time.time() - t0 > BUDGET_S / 2:
                    return n, "idle verdicts stopped at the time budget"
                try:
                    v = ask(idle_story(s), model, IDLE_SYSTEM, IDLE_CATEGORIES)
                except Exception as ex:
                    v = {"category": "error", "note": f"{type(ex).__name__}"}
                fh.write(json.dumps({"agent": agent, "ship": s["ship"], "start": s["start"], "seconds": s["seconds"],
                                     "judged": time.time(), **v}) + "\n")
                fh.flush()
                n += 1
    return n, None


def fetch_idle(prefixes=None):
    docs, down = {}, []
    for p in prefixes or AGENTS:
        try:
            docs[p] = get(f"{BASE}/{p}/live/idle", timeout=90)
        except Exception as e:
            down.append(f"{AGENTS[p]}: no idle view ({type(e).__name__})")
    return docs, down


def by_hours(d):
    return ", ".join(f"{k} {v['hours']:,.0f} h" for k, v in sorted((d or {}).items(), key=lambda kv: -kv[1]["hours"])[:5])


def idle_lines(p, d, days=1):
    """The digest's idle block for one agent."""
    h = d.get("last_24h") or {}
    out = [f"{AGENTS[p]}: {d.get('idle', 0)} of {d.get('haulers', 0)} haulers idle now"
           + (f", {d['stale_no']} on an outdated answer" if d.get("stale_no") else "")]
    if h.get("error"):
        out.append(f"  last 24 h: {h['error']}")
    elif h:
        out.append(f"  last 24 h: {h.get('idle_hours', 0):,.0f} idle ship-hours")
        out.append(f"  no trade here because: {by_hours(h.get('by_local')) or 'nothing logged yet'}")
        out.append(f"  not moving because: {by_hours(h.get('by_move')) or 'nothing logged yet'}")
    mine = [v for v in load(time.time() - days * 86400, IDLE_VERDICTS) if v.get("agent") == p and v.get("category") != "error"]
    if mine:
        by = defaultdict(lambda: [0, 0])
        for v in mine:
            by[v["category"]][0] += 1
            by[v["category"]][1] += v["seconds"]
        out.append(f"  Qwen on the {len(mine)} longest: " + ", ".join(
            f"{k} {n} ({s / 3600:.0f} h)" for k, (n, s) in sorted(by.items(), key=lambda kv: -kv[1][1])[:6]))
        notes = Counter(v["note"].strip().lower()[:80] for v in mine if v.get("note"))
        out += [f"  not on the list: {k}" + (f" ×{n}" if n > 1 else "") for k, n in notes.most_common(3)]
    return out


def idle_report(args):
    docs, down = fetch_idle(pick_agents(args))
    for p, d in docs.items():
        print("\n".join(idle_lines(p, d)))
        print("  longest idle now:")
        for s in d.get("ships", [])[:12]:
            print(f"    {s['ship']} {dur(s['idle_s'] * 1000)} in {s['system']}: {s['text']}")
    for x in down:
        print(x)


def fetch():
    docs, down = {}, []
    for prefix, name in AGENTS.items():
        try:
            docs[prefix] = get(f"{BASE}/{prefix}/live/trips", timeout=90)
        except Exception as e:
            down.append(f"{name}: no answer ({type(e).__name__})")
    return docs, down


def m(x):
    return f"{x / 1e6:+.2f}M" if abs(x) >= 1e5 else f"{x / 1e3:+.0f}k"


def digest(docs, down, days, note=None):
    since = time.time() - days * 86400
    verdicts = load(since)
    span = "24 h" if days == 1 else f"{days} days"
    out = [f"🔬 Trip autopsy, {datetime.now().astimezone().strftime('%a %-I:%M %p %Z')} (last {span})"]
    for prefix, d in docs.items():
        s = d.get("summary", {})
        q = s.get("rate_q", {})
        out.append(f"\n{d.get('agent', AGENTS[prefix])}: {s.get('episodes', 0)} rounds, net {m(s.get('net', 0))}, "
                   f"{s.get('losers', 0)} losers {m(s.get('lost', 0))}; net/{'call' if s.get('per') == 'calls' else 'order step'} "
                   f"p5 {q.get('p5')} · p25 {q.get('p25')} · p50 {q.get('p50')}")
        tags = sorted(((k, v) for k, v in d.get("tags", {}).items() if k != "loss"), key=lambda kv: kv[1]["n"], reverse=True)
        if tags:
            out.append("  agent tags: " + ", ".join(f"{k} {v['n']}" for k, v in tags[:6]))
        mine = [v for v in verdicts if v.get("agent") == prefix and v.get("category") != "error"]
        if mine:
            by = defaultdict(lambda: [0, 0])
            for v in mine:
                by[v["category"]][0] += 1
                by[v["category"]][1] += v["net"]
            ranked = sorted(by.items(), key=lambda kv: kv[1][1])
            out.append(f"  Qwen on {len(mine)} worst: " + ", ".join(f"{k} {n} ({m(net)})" for k, (n, net) in ranked[:6]))
            worst = min(mine, key=lambda v: v["net"])
            out.append(f"  worst: {worst['ship']} {m(worst['net'])}, {worst['category']}: {worst.get('evidence', '')[:220]}")
    notes = Counter(v["note"].strip().lower()[:80] for v in verdicts if v.get("note"))
    if notes:
        out.append("\nNot on the list (candidates for agent tags):")
        out += [f"  • {k}" + (f" ×{n}" if n > 1 else "") for k, n in notes.most_common(5)]
    if note:
        out.append(f"\n({note})")
    out += [f"🔴 {x}" for x in down]
    idle, idle_down = fetch_idle()
    if idle:
        out.append("\n💤 Idle haulers")
        for p, d in idle.items():
            out += idle_lines(p, d, days)
    out += [f"🔴 {x}" for x in idle_down]
    print("\n".join(out))


def pick_agents(args):
    named = [a for a in args if a in AGENTS]
    return named or list(AGENTS)


def time_report(args):
    h = lambda ms: f"{ms / 3.6e6:,.1f} h"
    for p in pick_agents(args):
        try:
            t = get(f"{BASE}/{p}/live/trip_time", timeout=90)
        except Exception as e:
            print(f"{AGENTS[p]}: no answer ({type(e).__name__})")
            continue
        tot = t.get("totals", {})
        print(f"{AGENTS[p]}: where order time went, last {t.get('hours', 24)} h "
              f"({t.get('traced', 0)} of {t.get('orders', 0)} orders have step timing)")
        if not tot.get("n"):
            print("  no step timing yet")
            continue
        own, q = tot["own_ms"], tot.get("queue_ms", 0)
        allt = own + tot["flight_ms"] + tot["wait_ms"] + tot["gap_ms"]
        pc = lambda x: f"{100 * x / max(1, allt):.0f} %"
        print(f"  flying {h(tot['flight_ms'])} ({pc(tot['flight_ms'])}), queued for the rate limiter {h(q)} ({pc(q)}), "
              f"step work {h(own - q)} ({pc(own - q)}), cooldowns/other waits {h(tot['wait_ms'])} ({pc(tot['wait_ms'])}), "
              f"idle between steps {h(tot['gap_ms'])} ({pc(tot['gap_ms'])})")
        print("  by step (count, median / p90 step time, queued, flying):")
        steps = sorted(t.get("by_step", {}).items(),
                       key=lambda kv: -(kv[1]["own_ms"] + kv[1]["flight_ms"] + kv[1]["wait_ms"] + kv[1]["gap_ms"]))
        for k, v in steps[:10]:
            print(f"    {k:16s} {v['n']:6,d}  {dur(v.get('own_p50_ms') or 0):>7s} / {dur(v.get('own_p90_ms') or 0):>7s}"
                  f"  queued {h(v.get('queue_ms', 0))}  flying {h(v['flight_ms'])}  waits {h(v['wait_ms'])}")
        print("  orders, actual vs the planner's predicted time (median / p90 ratio):")
        for k, v in sorted(t.get("by_order", {}).items(), key=lambda kv: -kv[1]["n"])[:8]:
            if v.get("with_pred"):
                print(f"    {k:12s} {v['n']:6,d}  {v['ratio_p50']}x / {v['ratio_p90']}x  "
                      f"over 2x: {v['over_2x']} of {v['with_pred']}")
            else:
                print(f"    {k:12s} {v['n']:6,d}  no prediction")
        lw = [w for w in t.get("late_wakes", []) if w.get("gap_ms", 0) >= 5000][:5]
        if lw:
            print("  longest idle gaps:")
            for w in lw:
                print(f"    {w['ship']} {dur(w['gap_ms'])} before {w['step']}  ({w['order'][:60]})")


def show(args):
    if not args:
        print("usage: show SHIP [N] | show worst [N] [erl|bw] | show TAG [N] [erl|bw]")
        return
    what = args[0]
    n = next((int(a) for a in args[1:] if a.isdigit()), 3)
    if what.upper().startswith(tuple(AGENTS.values())):
        ship = what.upper()
        p = next(k for k, v in AGENTS.items() if ship.startswith(v))
        try:
            d = get(f"{BASE}/{p}/live/trip/{ship}", timeout=90)
        except Exception as e:
            print(f"{ship}: no answer ({type(e).__name__})")
            return
        print(f"{ship}: {d.get('rounds_24h', 0)} finished rounds in 24 h, net {m(d.get('net_24h', 0))}")
        for e in d.get("rounds", [])[:n]:
            print("\n" + story(e))
        lo = d.get("last_orders", [])
        if lo:
            print(f"\nlast {len(lo)} orders, newest first (the round in flight included):")
            for o in lo:
                took = f", took {dur(o['span_s'] * 1000)}" if o.get("span_s") is not None else ""
                pred = f" vs predicted {dur(o['pred_s'] * 1000)}" if o.get("pred_s") else ""
                print(f"  {hms(o['t'])} {o['label'][:80]}  [{o['outcome']}{took}{pred}]")
        return
    docs, down = fetch()
    for x in down:
        print(x)
    rounds = []
    for p in pick_agents(args):
        for e in docs.get(p, {}).get("worst", []):
            if what == "worst" or what in e.get("tags", []):
                rounds.append(e)
    rounds.sort(key=lambda e: e.get("rate", 0))
    if not rounds:
        print(f"no rounds among the worst 60 per agent match '{what}'")
    for e in rounds[:n]:
        print("\n" + story(e))


if __name__ == "__main__":
    base = os.path.basename(sys.argv[0])
    mode = sys.argv[1] if len(sys.argv) > 1 else ("check" if "check" in base else "report")
    if mode == "time":
        time_report(sys.argv[2:])
        sys.exit(0)
    if mode == "idle":
        idle_report(sys.argv[2:])
        sys.exit(0)
    if mode == "show":
        show(sys.argv[2:])
        sys.exit(0)
    docs, down = fetch()
    if mode == "check":
        n, err = judge(docs)
        ni, _ = judge_idle(fetch_idle()[0])
        digest(docs, down, 1, err or f"{n} new rounds, {ni} idle spells judged")
    elif mode == "week":
        digest(docs, down, 7)
    else:
        digest(docs, down, 1)
