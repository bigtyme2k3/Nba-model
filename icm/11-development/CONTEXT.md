# Development and validation
**Read:** [validation workflow](../../.github/workflows/validate.yml), [requirements](../../requirements.txt), [tests](../../tests/), affected domain contracts.
**Process:** use a separate branch, record base SHA, trace source → consumer → evidence, review current diff and use focused fixture tests. The standard validation uses Python 3.11, compileall, Node client checks and unittest discovery. Run in isolated checkout; avoid live collectors/training/publishing.
**For docs-only:** confirm all added paths are documentation, relative links resolve, contracts agree with source, no executable/config/data diffs, no secret exposure. Existing CI path filters may not trigger on Markdown-only PRs; do not claim CI passed without a run.
**Output:** reviewable PR with test results, omissions and risk. Review using [REVIEW.md](REVIEW.md). No automatic merge.

