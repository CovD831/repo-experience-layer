# RC Evidence Artifact

The RC evidence artifact is the durable record for a release candidate. It captures the state of the release gate without depending on terminal scrollback or chat history.

## Purpose

- Prove release smoke checks passed before tagging.
- Keep doctor warnings and advisory items visible without treating every local condition as a blocker.
- Preserve the exact commit, timestamp, and commands used for later comparison.

## Recommended Filename

Use `release-evidence/<version-or-rc>/rc-evidence.json` for JSON output and optionally `release-evidence/<version-or-rc>/summary.md` for a short human-readable summary. The `release-evidence/` directory can stay local unless the maintainer explicitly wants to commit a release record.

## JSON Shape

```json
{
  "version": "0.1.0-rc.1",
  "commit": "<git sha>",
  "created_at": "YYYY-MM-DDTHH:MM:SSZ",
  "project": "/path/to/project",
  "rc_evidence": {},
  "pytest": {
    "command": "pytest -q",
    "status": "passed",
    "summary": "178 passed"
  },
  "docs_check": {
    "status": "ok"
  },
  "doctor": {
    "highest_severity": "warning",
    "release_blocking": false,
    "warnings": [],
    "advisory": []
  },
  "known_issues": [],
  "known_issues_policy": "docs/known-issues-policy.md",
  "release_notes": "docs/release-notes-template.md"
}
```

## Minimum Evidence

- `rc_evidence.ready_without_pytest` is true.
- `rc_evidence.checks.clean_install` is true.
- `rc_evidence.checks.doctor_no_release_blockers` is true.
- Full tests are run separately and recorded.
- Any doctor warning or advisory that remains is classified with the known issues policy and copied into release notes when required.

## Local Capture Flow

1. Run the release checklist.
2. Save the JSON output from the RC evidence verify command into the artifact file.
3. Add test and docs-check summaries.
4. Fill the release notes template.
5. Classify known issues before tagging.
