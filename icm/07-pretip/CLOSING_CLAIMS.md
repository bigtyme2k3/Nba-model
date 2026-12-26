# Closing paid-request safety (PR #48)

The safety gate covers closing capture only, not the existing forecast collector.
It does not change markets, books, 8–25 minute cutoff, quote pairing, prediction
authority, readiness thresholds, prices or the forward evidence epoch.

## Authorization

- Automatic pre-tip completion, push marker and manual paid dispatches all
  use the same `nba-closing-slate` job. Manual dispatch without a tip now runs
  the remaining slate; an exact ISO-8601 tip limits it to that tip. The legacy
  slate input remains accepted for dispatch compatibility. Recovery with both
  recovery inputs is offline and independent of this paid job.
- `closing_capture.py capture` refuses paid CLI access. The slate runner
  calls `closing_capture.capture` with `ClaimStore.authorize`. There is no
  unguarded paid/no-publish mode.
- Before paying, refresh the publication checkout from main; check strict
  receipts, prior verified ledger rows and all current-slate claims.
  An invalid/missing refresh, malformed safety record, unresolved prior claim,
  published provider halt, or unclear push outcome blocks further payment.
- `data/tracking/closing_claims/DATE/ESPN_EVENT_ID.json` is immutable and
  contains the slate, event ID, unique process token and claim time, **not**
  an observed quote, cost or result. A successful non-force push of the claim
  is the only authorization to dispatch the paid request. A claim is never
  automatically expired, retried or removed. A losing concurrent push cannot
  authorize payment. The earlier-tip window and ESPN pregame identity are
  rechecked after the push.
- The same process may authorize distinct events in a capture batch. The
  receipt records the exact token and terminal outcome for each authorized
  event. A reserved event that becomes too late or fails schedule recheck
  gets an explicit no-request terminal status, not a paid receipt. The
  next batch requires all claims to be durably resolved on main.
- Receipt bundle publication failure stops new paid requests immediately.
  Retry only the offline bundle publication, not the paid endpoint. A
  published HTTP 401/402/403/429 halt blocks further paid capture for that
  Eastern slate, including later runs; no automatic relay on a safety stop.
  Unresolved claims block future processes even when the artifact was lost.

## Recovery and acceptance

Use the existing seven-day `closing-slate-RUN-ATTEMPT` artifact recovery for
an unpublished complete bundle. Only its matching terminal receipt resolves
the associated claim. If the process died before writing a complete bundle or
a push acknowledgement was lost, leave the claim unresolved; do not delete it
or synthesize a receipt or closing quote. Review the runner summary and logs.
This deliberately trades possible missed closing coverage for quota safety.

Before activation check that no pre-merge old paid capture job is still running.
Observe a representative live slate: claim/receipt matching, actual API quota
headers, eligible games captured, cutoff timing and exact-book matches. Offline
tests do not prove live runner timing or GitHub permission/branch rules. Claims
are confined to the closing collector; normal pre-tip requests remain separate.
