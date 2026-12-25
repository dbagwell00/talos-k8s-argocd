#!/usr/bin/env python3
"""Forward Kismet alerts and a heartbeat to Loki, as syslog over UDP.

Kismet listens only on localhost. `ours` is true when one of our own access
point addresses is in the alert, so the alerting agent can ignore the neighbours' networks.
Our names and addresses live in /etc/kismet-watch.json on the sensor, not in git.
"""
import base64
import json
import os
import socket
import sys
import time
import urllib.request
from pathlib import Path

CONF = json.loads(Path("/etc/kismet-watch.json").read_text())
OURS = {m.lower() for m in CONF["macs"]}
SYSLOG = (CONF.get("syslog_host", "192.168.4.126"), 514)
URL = "http://127.0.0.1:2501"
BEAT_S, POLL_S = 300, 5
GRACE_S = 90  # Kismet takes a while to open the adapter on this CPU
MACS = ("source_mac", "dest_mac", "transmitter_mac", "other_mac")


def auth():
    kv = dict(l.strip().split("=", 1) for l in
              Path(os.environ["HOME"], ".kismet/kismet_httpd.conf").read_text().splitlines() if "=" in l)
    raw = f"{kv['httpd_username']}:{kv['httpd_password']}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def get(path):
    req = urllib.request.Request(URL + path, headers={"Authorization": auth()})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def send(sock, obj):
    stamp = time.strftime("%b %e %H:%M:%S")
    line = f"<13>{stamp} {socket.gethostname()} kismet-watch: {json.dumps(obj)}"
    sock.sendto(line.encode()[:4000], SYSLOG)


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    since, packets, next_beat, seen = time.time(), 0, time.time() + GRACE_S, {}
    down = 0
    while True:
        now = time.time()
        try:
            d = get(f"/alerts/last-time/{since:.6f}/alerts.json")
            for a in d if isinstance(d, list) else d.get("kismet.alert.list", []):
                f = {k.rsplit(".", 1)[-1]: v for k, v in a.items()}
                ts = float(f.get("timestamp", now))
                key = (f.get("hash"), ts, f.get("text"))
                if key in seen:
                    continue
                seen[key] = now
                since = max(since, ts)
                macs = [str(f.get(m, "")).lower() for m in MACS]
                cls = f.get("class") or f.get("header")
                if cls == "SYSTEM":
                    continue
                send(sock, {"type": "alert", "class": cls, "text": str(f.get("text", ""))[:400],
                            "ours": cls == "APSPOOF" or any(m in OURS for m in macs), "macs": macs})
            if now >= next_beat:
                src = get("/datasource/all_sources.json")
                n = sum(s.get("kismet.datasource.num_packets", 0) for s in src)
                running = any(s.get("kismet.datasource.running") for s in src)
                # Any channel we hop over has beacons, so a flat count means deaf.
                ok = bool(running and n > packets)
                send(sock, {"type": "heartbeat", "ok": ok, "packets": n,
                            "detail": "" if ok else "adapter hears nothing" if running else "adapter stopped"})
                if not ok:
                    sys.exit("sensor is deaf")  # systemd restarts both units
                packets, next_beat = n, now + BEAT_S
            seen = {k: t for k, t in seen.items() if now - t < 600}
            down = 0
        except (OSError, ValueError) as e:
            down += 1
            print(f"kismet not answering: {e}", file=sys.stderr)
            if down > 24:
                sys.exit("kismet is not answering")
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
