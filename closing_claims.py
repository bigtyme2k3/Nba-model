"""Durable, conservative authorization for closing-only paid odds requests.

A non-force push is the authorization boundary. A claim NEVER means a quote was
observed. No retry or expiration can authorize another request for that game.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import closing_capture as cc

CLAIMS = Path("data/tracking/closing_claims")
LEDGER = Path("data/history/nba_prop_closing_snapshots.jsonl")
TERMINAL = cc.PAID_STATUSES | {"CLAIMED_NO_REQUEST_LATE", "CLAIMED_NO_REQUEST_RECHECK_FAILED"}
TOKEN = re.compile(r"[a-f0-9]{32}")
EVENT = re.compile(r"[0-9]+")
HALTS = {401, 402, 403, 429}


class ClaimBlocked(RuntimeError):
    """Safety state unavailable, unresolved or halted; no additional requests."""


def git(repo, *args):
    env = dict(os.environ)
    env.pop("ODDS_API_KEY", None)
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, stdout=sys.stderr)


def refresh_main(repo):
    # Never inspect cached receipt state after a failed fetch or reset.
    git(repo, "fetch", "-q", "origin", "main")
    git(repo, "reset", "-q", "--hard", "origin/main")


def read_json(path):
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError("not an object")
        return value
    except (OSError, ValueError) as exc:
        raise ClaimBlocked("Unreadable safety record") from exc


class ClaimStore:
    def __init__(self, repo, target, *, token=None):
        self.repo = Path(repo)
        if date.fromisoformat(target).isoformat() != target:
            raise ValueError("Invalid slate date")
        self.target = target
        self.token = token or uuid.uuid4().hex
        if not TOKEN.fullmatch(self.token):
            raise ValueError("Invalid claim token")
        # Only claims this exact process has acknowledged may be pending while
        # capturing another event in the same batch. A restart gets a new token.
        self.owned = set()

    def state(self):
        """Freshly inspect all durable safety records; malformed means stop."""
        refresh_main(self.repo)
        claims = {}
        folder = self.repo / CLAIMS / self.target
        for path in sorted(folder.glob("*.json")):
            record = read_json(path)
            event, token = record.get("schedule_event_id"), record.get("claim_token")
            if (record.get("date") != self.target or record.get("version") != 1
                    or not isinstance(event, str) or not EVENT.fullmatch(event)
                    or not isinstance(token, str) or not TOKEN.fullmatch(token)
                    or path.stem != event or not cc.timestamp(record.get("claimed_at_utc"))):
                raise ClaimBlocked("Invalid closing claim")
            claims[event] = token
        resolved, paid = set(), set()
        for path in sorted((self.repo / cc.RECEIPTS / self.target).glob("*.json")):
            record = read_json(path)
            if record.get("date") != self.target or record.get("capture_policy") != cc.POLICY:
                raise ClaimBlocked("Conflicting receipt identity")
            attempts = record.get("attempts")
            if not isinstance(attempts, list) or any(not isinstance(a, dict) for a in attempts):
                raise ClaimBlocked("Invalid receipt attempts")
            if record.get("halted_http_status") in HALTS:
                raise ClaimBlocked("Provider halt already recorded for slate")
            for a in attempts:
                event = str(a.get("schedule_event_id") or "")
                if a.get("status") in cc.PAID_STATUSES and event:
                    paid.add(event)
                if (event in claims and a.get("claim_token") == claims[event]
                        and a.get("status") in TERMINAL):
                    resolved.add(event)
        unresolved = set(claims) - resolved - self.owned
        if unresolved:
            raise ClaimBlocked("Unresolved closing claim; recover receipt before paying")
        paid |= cc.published_games(self.repo / LEDGER, self.target)
        # Reservation means do not ever re-request, even if no request was sent.
        return set(claims) | paid

    def authorize(self, event):
        if not isinstance(event, str) or not EVENT.fullmatch(event):
            raise ClaimBlocked("Invalid schedule event ID")
        if event in self.state():
            return None
        path = CLAIMS / self.target / (event + ".json")
        dest = self.repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("x") as fh:
            json.dump({"version": 1, "date": self.target, "schedule_event_id": event,
                       "claim_token": self.token,
                       "claimed_at_utc": datetime.now(timezone.utc).isoformat()}, fh, indent=2)
            fh.write("\n")
        git(self.repo, "add", "--", str(path))
        git(self.repo, "commit", "-q", "-m", "Reserve NBA closing request " + event)
        # A lost or ambiguous push is never permission to call the provider.
        # A normal push rejects a concurrent different main commit.
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.owned.add(event)
        return self.token
