#!/usr/bin/env python3
"""Webhook route script for `ha-camera`: payload on stdin from Home Assistant.

Fetches the one Frigate snapshot the alert names, spools it with its text, and
returns. ha_camera_out.py (the `camera-alerts` cron job) delivers the spool.
Only stdlib, no credentials. A failed fetch still sends the text.
"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

HA = os.environ.get("HA_CAMERA_BASE", "http://192.168.1.37:8123")
HOME = Path(os.environ.get("HERMES_HOME", "/opt/data"))
SPOOL = HOME / "cache" / "ha-camera"
EVENT = re.compile(r"\d{10}\.\d{1,9}-[a-z0-9]{4,12}")
MAX_BYTES = 5_000_000


def clean(value, limit):
    """One line, bounded, and never able to name another file to attach."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return re.sub(r"(?i)media:|\[\[|\]\]", "", text)[:limit]


def fetch(event):
    url = f"{HA}/api/frigate/notifications/{event}/snapshot.jpg"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                data = r.read(MAX_BYTES + 1)
            if data[:2] == b"\xff\xd8" and len(data) <= MAX_BYTES:
                return data
            print("snapshot is not a usable JPEG", file=sys.stderr)
        except OSError as e:
            print(f"snapshot fetch failed: {e}", file=sys.stderr)
        if attempt < 2:
            time.sleep(1)
    return None


def main():
    p = json.load(sys.stdin)
    title, message = clean(p.get("title"), 120), clean(p.get("message"), 200)
    if not title:
        return 1
    event = str(p.get("event") or "")
    data = fetch(event) if EVENT.fullmatch(event) else None
    SPOOL.mkdir(parents=True, exist_ok=True)
    stem = f"{time.time_ns()}-{os.getpid()}"
    item = {"title": title, "message": message, "image": None}
    if data:
        image = SPOOL / f"{stem}.jpg"
        image.write_bytes(data)
        item["image"] = str(image)
    tmp = SPOOL / f"{stem}.tmp"
    tmp.write_text(json.dumps(item))
    tmp.rename(SPOOL / f"{stem}.json")
    print(json.dumps({"title": title, "picture": bool(data)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
