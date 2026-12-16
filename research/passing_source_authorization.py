"""Manual approval gate for offline tracking research inputs; not a legal determination."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


def require_authorized_tracking(manifest_path, input_path):
    """Require a separately reviewed, owner-approved source and exact input hash.

    An assertion here is not a license. The owner must verify the evidence before
    using real data for the intended basketball betting-model research.
    """
    try:
        m = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if not isinstance(m, dict):
            raise ValueError("manifest must be an object")
        fields = ("provider", "source_url", "rights_evidence", "owner_approval_reference", "retrieved_at_utc")
        if any(not isinstance(m.get(k), str) or not m[k].strip() for k in fields):
            raise ValueError("missing source or approval provenance")
        url = urlparse(m["source_url"])
        host = (url.hostname or "").lower().rstrip(".")
        if url.scheme != "https" or not host or url.username or url.password:
            raise ValueError("invalid source URL")
        if host == "nba.com" or host.endswith(".nba.com") or host == "nba.net" or host.endswith(".nba.net"):
            raise ValueError("public NBA site tracking is blocked for the intended use")
        if m.get("rights_review_status") != "VERIFIED_FOR_INTENDED_USE":
            raise ValueError("tracking-source permission is not verified")
        t = datetime.fromisoformat(m["retrieved_at_utc"].replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise ValueError("retrieval timestamp must include timezone")
        if m.get("input_sha256") != hashlib.sha256(Path(input_path).read_bytes()).hexdigest():
            raise ValueError("manifest does not match input")
        return m
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"tracking input blocked: {exc}") from exc
