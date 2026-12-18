#!/usr/bin/env python3
"""`camera-alerts` cron job (--no-agent): print spooled alerts for delivery.

The webhook fires this at once. The job's own one-minute schedule only picks up
an alert that arrived while a previous run was still sending. Silent when empty.
"""
import json
import os
import time
from pathlib import Path

SPOOL = Path(os.environ.get("HERMES_HOME", "/opt/data")) / "cache" / "ha-camera"
STALE_S, KEEP_IMAGES_S = 3600, 86400


def main():
    if not SPOOL.is_dir():
        return
    now, out = time.time(), []
    for f in sorted(SPOOL.glob("*.json")):
        try:
            item, age = json.loads(f.read_text()), now - f.stat().st_mtime
        except (OSError, ValueError):
            f.unlink(missing_ok=True)
            continue
        f.unlink(missing_ok=True)
        if age > STALE_S:
            continue
        lines = [item["title"], item["message"]]
        if item.get("image") and Path(item["image"]).is_file():
            lines.append(f"MEDIA:{item['image']}")
        else:
            lines.append("(no picture)")
        out.append("\n".join(x for x in lines if x))
    for f in [*SPOOL.glob("*.jpg"), *SPOOL.glob("*.tmp")]:
        try:
            if now - f.stat().st_mtime > KEEP_IMAGES_S:
                f.unlink()
        except OSError:
            pass
    if out:
        print("\n\n".join(out))


if __name__ == "__main__":
    main()
