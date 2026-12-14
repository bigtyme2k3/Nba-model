"""Validate and archive one closing capture artifact, then append its evidence.

This is an offline, idempotent replay path. No credentials or network calls.
A run-specific raw CSV and receipt are immutable; the schedule view can advance
but an older recovered bundle cannot replace a newer schedule.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from closing_capture import POLICY
from game_markets import timestamp


def archive(source, destination):
    content = source.read_bytes()
    if destination.exists():
        if destination.read_bytes() != content:
            raise ValueError("Conflicting immutable capture archive: " + str(destination))
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as fh:
        fh.write(content)


def publish_bundle(bundle, root=Path(".")):
    manifest = json.loads((bundle / "manifest.json").read_text())
    target = date.fromisoformat(manifest["date"]).isoformat()
    run = manifest["run_key"]
    if manifest.get("policy") != POLICY or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run):
        raise ValueError("Unexpected capture manifest")
    csv = bundle / "raw" / f"sportsbook_props_closing_{target}.csv"
    receipt = bundle / "tracking" / "closing_receipts" / target / f"{run}.json"
    schedule = bundle / "tracking" / "closing_schedule" / f"{target}.json"
    rec = json.loads(receipt.read_text())
    sched = json.loads(schedule.read_text())
    df = pd.read_csv(csv, dtype={"event_id": str, "schedule_event_id": str})
    if (rec.get("date") != target or rec.get("capture_policy") != POLICY
            or sched.get("date") != target or manifest.get("rows") != len(df)
            or rec.get("rows") != len(df) or not timestamp(sched.get("generated_at_utc"))
            or not timestamp(rec.get("completed_at_utc"))):
        raise ValueError("Capture bundle metadata disagrees")
    captured = {(str(x["schedule_event_id"]), str(x["provider_event_id"])): x
                for x in rec.get("attempts", []) if x.get("status") == "CAPTURED"}
    for (schedule_id, provider_id), group in df.groupby(["schedule_event_id", "event_id"], dropna=False):
        item = captured.get((str(schedule_id), str(provider_id)))
        if not item or item["rows"] != len(group):
            raise ValueError("Capture receipt lacks matching event rows")
    if sum(item["rows"] for item in captured.values()) != len(df):
        raise ValueError("Capture receipt row totals disagree")

    archived = root / "data/raw/closing_captures" / target / f"{run}.csv"
    archive(csv, archived)
    archive(receipt, root / "data/tracking/closing_receipts" / target / f"{run}.json")
    latest = root / "data/tracking/closing_schedule" / f"{target}.json"
    previous = timestamp(json.loads(latest.read_text()).get("generated_at_utc")) if latest.exists() else None
    if previous is None or timestamp(sched["generated_at_utc"]) > previous:
        latest.parent.mkdir(parents=True, exist_ok=True)
        latest.write_bytes(schedule.read_bytes())
    subprocess.run([sys.executable, "closing_market.py", "--date", target, "--input",
                    str(archived.relative_to(root))], cwd=root, check=True)
    return target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", required=True, type=Path)
    args = parser.parse_args()
    print("Published capture bundle for " + publish_bundle(args.bundle))


if __name__ == "__main__":
    main()
