#!/usr/bin/env python3
"""Read-only SpaceTraders agent helper for Hermes. Talks only to st-readonly.

Prints short human summaries, never raw multi-MB JSON, so a local model's
context survives the answer.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = os.environ.get("ST_BASE", "http://st-readonly.hermes.svc.cluster.local:8080")
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Los_Angeles")
except Exception:  # no tzdata: fall back to UTC, labelled as such
    TZ = timezone.utc


def get(path, timeout=60):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{path}: HTTP {e.code} {e.read()[:200].decode(errors='replace')}")
    except Exception as e:
        raise SystemExit(f"{path}: unreachable ({e})")


def try_get(path):
    try:
        return get(path)
    except SystemExit as e:
        return {"_error": str(e)}


def c(n):
    return "n/a" if n is None else f"{int(n):,}"


def signed(n):
    return "n/a" if n is None else f"{int(n):+,}"


def when(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%a %-I:%M %p %Z")


def erl_symbol(state):
    return ((state.get("agent") or {}).get("agent") or {}).get("symbol")


def py_symbol():
    groups = try_get("/py/api/mining/groups")
    for ship in (groups.get("asteroid_for_ship") or {}):
        return ship.rsplit("-", 1)[0]
    return "TURKEYBOI1"


def py_history():
    chart = get("/py/api/chart", timeout=90)
    agents = chart.get("agents") or {}
    out = {}
    for prefix, a in agents.items():
        h = a.get("credits_history") or []
        if h:
            out[prefix] = h
    return out


def delta_at(hist, seconds):
    """Credits now minus credits at the last point at or before now-seconds."""
    now_ts, now_c = hist[-1][0], hist[-1][1]
    cutoff = now_ts - seconds
    if hist[0][0] > cutoff:
        return None
    lo, hi = 0, len(hist) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if hist[mid][0] <= cutoff:
            lo = mid
        else:
            hi = mid - 1
    return now_c - hist[lo][1]


def cmd_pnl_erl(brief=False, prefix="erl"):
    p = get(f"/{prefix}/live/pnl")
    fleet = p.get("fleet") or {}
    for window in ("hour", "day", "reset"):
        w = fleet.get(window)
        if not w:
            continue
        print(f"  {window:>5}: net {signed(w.get('net'))}  operating {signed(w.get('operating'))}"
              f"  ({signed(w.get('net_per_hour'))}/h net)")
        if not brief:
            cats = sorted((w.get("by_category") or {}).items(), key=lambda kv: -abs(kv[1]))
            print("         " + ", ".join(f"{k} {signed(v)}" for k, v in cats if v))


def cmd_pnl_py():
    hists = py_history()
    if not hists:
        print("  no credit history")
        return
    for prefix, h in hists.items():
        print(f"  {prefix}: {c(h[-1][1])} credits as of {when(h[-1][0])}")
        for label, secs in (("1h", 3600), ("6h", 21600), ("24h", 86400), ("7d", 604800)):
            d = delta_at(h, secs)
            print(f"    {label:>3}: " + (signed(d) if d is not None
                                          else f"n/a (history starts {when(h[0][0])})"))


def leaderboard_rows():
    lb = get("/st/leaderboard")
    return lb, (lb.get("leaderboards") or {}).get("mostCredits") or []


def rank_of(credits, rows):
    if credits is None:
        return "?"
    above = sum(1 for r in rows if r.get("credits", 0) > credits)
    return f"#{above + 1}" if above < len(rows) else f"below top {len(rows)}"


NAMES = {"erl": "GOBBLICIDE", "bw": "BLOODWATTLE"}


def cmd_summary(_):
    try:
        lb, rows = leaderboard_rows()
    except SystemExit as e:
        lb, rows = {}, []
        print(f"(leaderboard unavailable: {e})")
    clock = None
    for p in ("erl", "bw"):
        state = try_get(f"/{p}/live/state")
        sym = (erl_symbol(state) if "_error" not in state else None) or NAMES[p]
        print(f"== {p} ({sym})")
        if "_error" in state:
            print(f"  {state['_error']}")
            continue
        a = state.get("agent") or {}
        print(f"  credits {c(a.get('credits'))}  ships {a.get('ships')} ({a.get('ships_idle')} idle)"
              f"  rank {rank_of(a.get('credits'), rows)}")
        try:
            cmd_pnl_erl(brief=True, prefix=p)
        except SystemExit as e:
            print(f"  pnl: {e}")
        if clock is None:
            clock = try_get(f"/{p}/live/clock")
    if clock and "_error" not in clock:
        print(f"== reset clock: phase {clock.get('phase')}, {clock.get('hours_left')}h left")
    if lb:
        nxt = (lb.get("serverResets") or {}).get("next")
        print(f"== server: reset {lb.get('resetDate')}, next reset {nxt}")


def cmd_pnl(args):
    if args.agent in ("erl", "bw"):
        print(f"== {args.agent} ({NAMES[args.agent]}) P&L")
        cmd_pnl_erl(prefix=args.agent)
    else:
        print("== py P&L (net credit change)")
        cmd_pnl_py()


def cmd_leaderboard(_):
    lb, rows = leaderboard_rows()
    print(f"Reset {lb.get('resetDate')}; next {(lb.get('serverResets') or {}).get('next')}")
    print("Most credits:")
    for i, r in enumerate(rows, 1):
        print(f"  {i:>2}. {r.get('agentSymbol'):<16} {c(r.get('credits'))}")
    charts = (lb.get("leaderboards") or {}).get("mostSubmittedCharts") or []
    if charts:
        print("Most charts:")
        for i, r in enumerate(charts, 1):
            print(f"  {i:>2}. {r.get('agentSymbol'):<16} {c(r.get('chartCount'))}")
    ours = []
    for p in ("erl", "bw"):
        state = try_get(f"/{p}/live/state")
        if "_error" not in state:
            ours.append((erl_symbol(state) or NAMES[p], ((state.get("agent") or {}).get("credits"))))
    print("Ours:")
    for sym, cr in ours:
        print(f"  {sym:<16} {c(cr)}  -> {rank_of(cr, rows)}")


def cmd_logs(args):
    q = {"minutes": args.minutes, "limit": args.limit}
    if args.grep:
        q["grep"] = args.grep
    d = get(f"/logs/{args.agent}?" + urllib.parse.urlencode(q))
    lines = []
    for stream in (d.get("data") or {}).get("result") or []:
        for ts, line in stream.get("values") or []:
            lines.append((int(ts), line))
    lines.sort()
    if not lines:
        print(f"no {args.agent} log lines in the last {args.minutes} min"
              + (f" matching {args.grep!r}" if args.grep else ""))
        return
    for ts, line in lines:
        t = datetime.fromtimestamp(ts / 1e9, TZ).strftime("%-I:%M:%S %p")
        print(f"{t} {line[:400]}")


def raw(path):
    d = get(path)
    s = json.dumps(d, indent=1)
    print(s[:6000] + ("\n... (truncated)" if len(s) > 6000 else ""))


# ── the operator console: one ship, one system, the fleet, the rivals ─────────

AGENT_OF = {"GOBBLICIDE": "erl", "BLOODWATTLE": "bw"}


def hhmmss(ms):
    s = max(0, int(ms) // 1000)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def short(ms):
    s = int(ms or 0) // 1000
    if s >= 3600: return f"{s // 3600}h{s % 3600 // 60:02d}m"
    if s >= 60: return f"{s // 60}m{s % 60:02d}s"
    return f"{s}s" if s else f"{int(ms or 0)}ms"


def clock(ms):
    return datetime.fromtimestamp(ms / 1000, TZ).strftime("%-I:%M %p %Z")


def agent_of(sym):
    p = AGENT_OF.get(sym.upper().split("-")[0])
    if not p:
        raise SystemExit(f"{sym}: not one of our ships (GOBBLICIDE-*, BLOODWATTLE-*)")
    return p


def pretty_step(s):
    """`{jump,<<"X1-A-B">>}` (the agent's raw term) -> `jump X1-A-B`."""
    import re
    m = re.match(r'^\{(\w+),(.*)\}$', s or "")
    if not m:
        return s
    return m.group(1) + " " + " ".join(re.findall(r'<<"([^"]*)">>', m.group(2)) or [m.group(2)])


def step_line(st):
    bits = [pretty_step(st.get("s", "?"))]
    if st.get("state") == "done":
        bits.append(short(st.get("ms")))
        if st.get("q", 0) >= 1000: bits.append(f"(queued {short(st['q'])})")
        if st.get("w"): bits.append(f"then {'flight' if st.get('mode') else 'wait'} {short(st['w'])}")
        if st.get("mode"): bits.append(st["mode"])
        if st.get("fuel"): bits.append(f"fuel {st['fuel']}")
        if st.get("gap", 0) >= 5000: bits.append(f"[idle {short(st['gap'])} before]")
        if st.get("o") not in (None, "ok", "defer"): bits.append(f"<{st['o']}>")
    return "  ".join(bits)


def cmd_ship(args):
    sym = args.ship.upper()
    p = agent_of(sym)
    d = get(f"/{p}/live/ship/{sym}")
    now = d.get("now") or time.time() * 1000
    hull = d.get("hull") or {}
    print(f"=== {sym} ({d.get('role', '?').upper()}/{d.get('frame', '?')}) | claim: {d.get('claim')} | {d.get('phase')} ===")
    print(f" Loc: {d.get('waypoint')} ({d.get('status')})  system {d.get('system')}  speed {hull.get('speed')} {hull.get('flight_mode', '')}")
    w = d.get("waiting")
    wait = f" [{w['on']}: {hhmmss(w['ms'])}, until {clock(w['until'])}]" if w else ""
    print(f" Fuel: {d.get('fuel')}/{d.get('fuel_capacity')} | Cargo: {d.get('cargo')}/{d.get('cargo_capacity')}{wait}")
    o = d.get("order")
    if not o:
        idle = d.get("idle") or {}
        print(" Job: none (idle" + (f" {short(idle['idle_s'] * 1000)})" if idle else ")"))
        if idle: print(f"   why: {idle['text']}  [{idle['local']} / {idle['move']}]")
    else:
        head = f" Job: {o.get('label')} [{o.get('class')}]"
        extra = []
        if d.get("order_started"): extra.append(f"started {clock(d['order_started'])}")
        if d.get("order_pred_s"): extra.append(f"predicted {short(d['order_pred_s'] * 1000)}")
        if d.get("order_eta"):
            late = now - d["order_eta"]
            extra.append(f"ETA {clock(d['order_eta'])}" + (f" ({short(late)} late)" if late > 60000 else ""))
        print(head + (f"  ({', '.join(extra)})" if extra else ""))
        job = d.get("job") or {}
        if job.get("untimed_done"):
            print(f"   ✓ {job['untimed_done']} earlier step(s), not timed")
        for st in job.get("steps", []):
            mark = {"done": "✓", "current": "▶", "todo": "·"}.get(st.get("state"), " ")
            line = step_line(st)
            if st.get("state") == "current" and w:
                line += f"   [WAITING {w['on']} {hhmmss(w['ms'])}]"
            print(f"   {mark} {line}")
        inj = {k: v for k, v in (o.get("injections") or {}).items() if v}
        if inj: print(f"   recovery steps injected: {inj}")
    cost = d.get("cargo_cost") or []
    if cost:
        print(" Cargo:")
        for g in cost:
            if g.get("avg_paid") is not None:
                unpriced = g["units"] - g.get("priced_units", 0)
                tail = f" (+{unpriced} unpriced)" if unpriced > 0 else ""
                print(f"   {g['good']}: {g['units']} @ {g['avg_paid']:,}cr = {g['cost']:,}cr{tail}")
            else:
                print(f"   {g['good']}: {g['units']} (no purchase in 12 h)")
    for k, v in (d.get("conditions") or {}).items():
        if v.get("message") and v.get("status") == "false" and k != "order_failed":
            print(f" {k}: {v['message']}")


def ships_of(p):
    return get(f"/{p}/live/ships", timeout=120).get("ships", [])


def agents_arg(a):
    return [a] if a in ("erl", "bw") else ["erl", "bw"]


def cmd_system(args):
    sys_ = args.system.upper()
    for p in agents_arg(args.agent):
        here = [s for s in ships_of(p) if s.get("system") == sys_]
        name = {"erl": "GOBBLICIDE", "bw": "BLOODWATTLE"}[p]
        print(f"=== {name} in {sys_} ({len(here)} ships) ===")
        now = time.time() * 1000
        for s in sorted(here, key=lambda s: (s.get("role") != "hauler", s.get("symbol"))):
            o = s.get("order") or {}
            rem = o.get("remaining") or []
            cur = f" ▶ {pretty_step(rem[0])}" if rem else ""
            t = ""
            if s.get("arrival_ms", 0) > now: t = f" [transit {hhmmss(s['arrival_ms'] - now)}]"
            elif s.get("cooldown_ms", 0) > now: t = f" [cooldown {hhmmss(s['cooldown_ms'] - now)}]"
            print(f" {s['symbol']} ({s.get('role')}/{s.get('frame', '').replace('FRAME_', '')}) {s.get('waypoint')} {s.get('status')}"
                  f" | fuel {s.get('fuel')}/{s.get('fuel_capacity')} cargo {s.get('cargo')}/{s.get('cargo_capacity')}{t}")
            if o:
                print(f"    {o.get('label', '')[:90]}  ({o.get('done', 0)}/{o.get('done', 0) + len(rem)}){cur}")


def table(rows, head):
    w = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h)) for i, h in enumerate(head)]
    print("  ".join(str(h).ljust(w[i]) for i, h in enumerate(head)))
    print("  ".join("-" * w[i] for i in range(len(head))))
    for r in rows:
        print("  ".join(str(x).ljust(w[i]) for i, x in enumerate(r)))


def cmd_fleet(args):
    from collections import Counter
    for p in agents_arg(args.agent):
        ships = ships_of(p)
        now = time.time() * 1000
        name = {"erl": "GOBBLICIDE", "bw": "BLOODWATTLE"}[p]
        idle = lambda s: not s.get("order")
        transit = lambda s: s.get("status") == "IN_TRANSIT"
        cool = lambda s: s.get("cooldown_ms", 0) > now
        roles = Counter(s.get("role") for s in ships)
        nav = Counter(s.get("status") for s in ships)
        print(f"\n{name} fleet: {len(ships)} ship(s)")
        print("Roles: " + " | ".join(f"{n} {r}s" for r, n in roles.most_common()))
        print("Nav status: " + " ".join(f"{k} {v}" for k, v in nav.most_common()))
        idles = Counter(s.get("role") for s in ships if idle(s))
        print("Idle (no order): " + (", ".join(f"{v} {k}" for k, v in idles.most_common()) or "none"))
        rows = []
        frames = Counter(s.get("frame") for s in ships)
        for f, n in frames.most_common():
            fs = [s for s in ships if s.get("frame") == f]
            rows.append([f, n, f"{100 * n / len(ships):.1f}%", sum(map(transit, fs)), sum(map(cool, fs)), sum(map(idle, fs)),
                         sum(s.get("cargo", 0) for s in fs)])
        print()
        table(rows, ["frame", "count", "share", "transit", "cooldown", "idle", "cargo"])
        print()
        claims = Counter(s.get("claim") for s in ships)
        table([[k, v, f"{100 * v / len(ships):.1f}%"] for k, v in claims.most_common()], ["claim (owner)", "count", "share"])
        classes = Counter((s.get("order") or {}).get("class") for s in ships if s.get("order"))
        if classes:
            print("\nOrders running: " + ", ".join(f"{v} {k}" for k, v in classes.most_common()))


def k(n):
    if n is None: return "?"
    a = abs(n)
    if a >= 1e9: return f"{n / 1e9:.1f}B"
    if a >= 1e6: return f"{n / 1e6:.1f}M"
    if a >= 1e3: return f"{n / 1e3:.1f}K"
    return f"{n:.0f}"


def sk(n):
    return "?" if n is None else ("+" if n > 0 else "") + k(n)


def cmd_rivals(args):
    d = None
    for p in ("bw", "erl"):
        d = try_get(f"/{p}/live/rivals")
        if d.get("agents"):
            break
    if not d or not d.get("agents"):
        raise SystemExit(f"rival board unavailable: {d.get('error') or d.get('_error') if d else 'no answer'}")
    rows = []
    def gate_pct(a):
        g = a.get("gate") or {}
        return (g.get("fulfilled") or 0) / g["required"] if g.get("required") else (1.0 if g.get("complete") else -1)
    ags = d["agents"]
    if args.by == "gate": ags = sorted(ags, key=lambda a: -gate_pct(a))
    for i, a in enumerate(ags[:args.n], 1):
        g = a.get("gate") or {}
        gate = (f"{g.get('fulfilled', 0):,}/{g['required']:,}/{100 * gate_pct(a):.0f}%" if g.get("required")
                else ("built" if g.get("complete") else "?"))
        cr, sh = a.get("credits"), a.get("ships") or 0
        d1 = None if a.get("credits_1h") is None else cr - a["credits_1h"]
        s1 = None if a.get("ships_1h") is None else sh - a["ships_1h"]
        d24 = None if a.get("credits_24h") is None else (cr - a["credits_24h"]) / 24
        ours = " *" if a["agent"] in ("GOBBLICIDE", "BLOODWATTLE") else ""
        rows.append([a.get("rank", i), a["agent"][:14] + ours, k(cr), sh, gate, k(cr / sh) if sh else "?",
                     sk(d1), "?" if s1 is None else f"{s1:+d}", sk(d24)])
    print(f"Rivals, reset {d.get('reset')}, {'by gate progress' if args.by == 'gate' else 'most credits'}"
          + (f", board at {clock(d['last'])}" if d.get("last") else ""))
    table(rows, ["#", "Agent", "Credits", "Ships", "Gate", "Cr/ship", "Net C 1h", "S 1h", "Net C/h 24h"])
    print("Rates: net credit-balance change (purchases included). * = ours.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary").set_defaults(fn=cmd_summary)
    p = sub.add_parser("pnl")
    p.add_argument("agent", choices=["erl", "bw", "py"])
    p.set_defaults(fn=cmd_pnl)
    sub.add_parser("leaderboard").set_defaults(fn=cmd_leaderboard)
    p = sub.add_parser("logs")
    p.add_argument("agent", choices=["erl", "bw", "py"])
    p.add_argument("--minutes", type=int, default=15)
    p.add_argument("--grep", default="")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_logs)
    p = sub.add_parser("ship")
    p.add_argument("ship")
    p.set_defaults(fn=cmd_ship)
    p = sub.add_parser("system")
    p.add_argument("system")
    p.add_argument("agent", nargs="?", default="")
    p.set_defaults(fn=cmd_system)
    p = sub.add_parser("fleet")
    p.add_argument("agent", nargs="?", default="")
    p.set_defaults(fn=cmd_fleet)
    p = sub.add_parser("rivals")
    p.add_argument("--by", choices=["credits", "gate"], default="credits")
    p.add_argument("-n", type=int, default=30)
    p.set_defaults(fn=cmd_rivals)
    p = sub.add_parser("erl")
    p.add_argument("view")
    p.set_defaults(fn=lambda a: raw(f"/erl/live/{a.view}"))
    p = sub.add_parser("bw")
    p.add_argument("view")
    p.set_defaults(fn=lambda a: raw(f"/bw/live/{a.view}"))
    p = sub.add_parser("py")
    p.add_argument("path")
    p.set_defaults(fn=lambda a: raw(f"/py/{a.path.lstrip('/')}"))
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
