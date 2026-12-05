# Independent reviewer handoff
Review the ICM V1 PR against its merge base, read AGENTS.md and icm/CONTEXT.md, then sample each domain contract against actual code and workflow YAML.

1. Check routing completeness, relative links and scope. Identify contradictions, stale thresholds, duplicate sources of truth and excessive context.
2. Trace prediction → qualification → ledger → grading → calibration; verify V2/MC and final availability boundaries.
3. Verify every changed path is Markdown; no model, config, workflow, generated output, ledger, data or secret changes.
4. Try three read-only task routes: zero qualifying bets, MC calibration status, missed final availability check. List actual files needed and any gaps.
5. Report severity (blocking/major/minor), file/location, source evidence, proposed fix and tests actually run. Do not change code, trigger paid workflows, merge or promote. Return findings for owner approval.

