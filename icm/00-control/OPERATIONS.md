# Runtime dispatch and run history

## Dispatch ownership
Repository workflow YAML is authoritative for execution and defaults, not external schedules. [Daily pipeline](../../.github/workflows/daily_pipeline.yml) explicitly documents an external 10:13 AM ET dispatch as primary and a UTC cron backstop (the comment says 8:23 AM ET; UTC cron does not track DST). The independent review dated 2026-12-05 additionally reports Claude-side early read around 9:13 AM ET, adjusted pre-tip dispatches with overridden windows, and 3 AM ET overnight grading. These are reported schedules, not independently verified current task definitions; 9:13 vs 10:13 may represent different stages. Actual task names, prompt locations and current settings are external to this public repository. Ask the owner or inspect the scheduler with authorized access; never invent a prompt path, expose private prompts, or create a duplicate dispatcher.

[Pre-tip](../../.github/workflows/pretip_refresh.yml), [overnight](../../.github/workflows/overnight_reconcile.yml), [closing](../../.github/workflows/closing_market.yml), and [final availability](../../.github/workflows/final_availability.yml) have their own triggers. No external final-availability dispatcher was identified in the review; verify owner-side schedules before asserting none exists.

## Shared publication queue
Daily, pre-tip, overnight and the closing/final-availability publish jobs use the `nba-model-publish` concurrency group. With `cancel-in-progress: false` and default single-pending mode, a new pending run can replace an older pending run; it does not cancel the running job. See [GitHub concurrency documentation](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency). Closing and final-availability capture jobs are separate from their locked publish jobs. Inspect actual job state before attributing a miss to the queue.

## Read-only diagnosis
Start with [Actions history](https://github.com/bigtyme2k3/Nba-model/actions). With authorized GitHub CLI access:
- `gh api repos/bigtyme2k3/Nba-model/actions/workflows/WORKFLOW.yml/runs --paginate`
- `gh api repos/bigtyme2k3/Nba-model/actions/runs/RUN_ID/jobs`
- `gh api repos/bigtyme2k3/Nba-model/actions/runs/RUN_ID/artifacts`
- If workflow-specific API access is unavailable, inspect repository-wide run history and filter by workflow name.

Record trigger, scheduled vs actual start, input overrides (when available), run/job conclusion, capture coverage and publish state; inspect logs for eligibility and errors. Distinguish skipped/no eligible game, delayed, canceled, failed, successful capture, and successful publication. A green run alone does not prove data was collected. No workflow dispatch, queue configuration or schedule changes for diagnosis without approval.
