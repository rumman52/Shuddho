# V-01 ruleset inspection credential (staging prerequisite)

## Why the native ruleset can exist while CI fails

GitHub deliberately **redacts `bypass_actors`** from the GET
`/repos/{owner}/{repo}/rulesets/{id}` response unless the caller has
**write access to that ruleset**. A standard `GITHUB_TOKEN` with
`contents: read` can see the configured rules while still
being unable to verify that bypass actors are absent. The source audit
must **fail closed** in that case; never interpret a missing
`bypass_actors` field as an empty list.

Official documentation: https://docs.github.com/en/rest/repos/rules#get-a-repository-ruleset

## Main CI and release qualification

The owner's latest 26 December 2026 instruction restores the original
**`test-and-build`** entry with nothing extra. The live ruleset `27324410` and
checked-in `infra/github/main-ruleset.json` contain exactly that GitHub Actions
check (`15368`), with the original strict/up-to-date policy and no creation
exception. No new workflow, job or additional check is required. Staging source
validation continues without a successful-CI prerequisite.

The protected `main` push in `ci.yml` selects `main-ci`; staging callers retain
the `release` selector for compatibility. Both modes verify the same single-check
policy. The audit still requires a protected main branch, an active repository
ruleset with the exact main selector, an explicitly empty bypass list,
pull requests, resolved review conversations and protection against
deletion and force pushes. Missing credentials and failed audits remain visible
as failed diagnostics; only the original `test-and-build` result is a required
native merge check.

The drift report flags missing, changed or additional required checks. A green main
push always reports `qualified=false`. It grants no staging or production
authority. Historical release qualification receipts remain evidence of the
checks actually performed; restoring one check does not manufacture a passing
receipt or complete hosted acceptance.

## Operator-controlled credential prerequisite

1. Install the dedicated GitHub App and configure the two GitHub Actions
   environments using the [infrastructure runbook](../infra/README.md#authorize-the-github-ruleset-audit).
2. The main-push audit mints a short-lived installation token restricted to
   Shuddho. The audit uses it to read the protected branch and ruleset details.
3. PA-10 `source_gate` uses `github.token` to check the exact current `main` SHA.
   It does not query Actions runs/jobs or require a completed or successful run.
   A separate
   live ruleset audit in `v01-governance` must pass before the workflow enters
   `pa10-staging`. After staging approval, the workflow repeats the audit
   before accessing the database or invoking Render and other providers.
4. Verify the native policy audit against the exact protected `main` SHA before
   staging operations. Pending, failed, cancelled, skipped or absent CI results
   are not source-validation blockers; a wrong repository, ref or stale SHA is.
5. Inspect effective native protection to confirm only `test-and-build` is required,
   zero required approvals and retained review-thread, deletion and force-push
   rules. Do not describe a read-only configuration check as an actual merge
   exercise. No merge is required to adopt this policy.

## Missing App inputs and existing main ruleset: operator checklist

- In GitHub **Settings → Environments → v01-governance**, restrict deployments to
  main and configure the Actions environment variable
  `V01_RULESET_APP_CLIENT_ID` and environment secret
  `V01_RULESET_APP_PRIVATE_KEY`. The existing PA-10 runbook separately describes
  the already-approved `pa10-staging` binding; do not change staging in WP01.
- Use the complete downloaded PEM, including both boundary lines. The SHA256
  fingerprint shown on the App page cannot sign a token. Main CI can also
  restore missing boundaries around an intact PKCS#1 RSA body after a local
  OpenSSL check. Only a boolean is written to the step output. The saved
  secret stays unchanged. Incomplete key data requires a fresh copy of the
  full PEM. The release policy continues to use the original input directly.
- Install the dedicated App on Shuddho only, with repository Contents: Read
  and Administration: Read and write (needed for unredacted bypass actors).
  Do not add the App to the ruleset bypass list.
- A missing/blank input fails the composite action with `BLOCKED_OPERATOR`
  and the exact missing setting name. Do not paste values in chat, source,
  issues or logs. Never replace the App with an elevated workflow token or PAT.
- Inspect the current main SHA and ruleset ID 27324410. From a secure,
  administrator-authorized environment with the existing scoped audit
  credential supplied as `GITHUB_TOKEN` through the secure environment
  (never printed or embedded in a command), use the already-reviewed
  reconciler in dry-run mode:

  ```bash
  python -m scripts.reconcile_main_ruleset --repository rumman52/Shuddho --expected-main-sha "<current-full-main-sha>"
  ```

  Do not pass `--apply` for WP01. Review the fingerprint and drift against
  `infra/github/main-ruleset.json`.
- Keep the current **Shuddho main review and CI** ruleset at zero required
  approvals, with stale-review dismissal and last-push approval off. Keep the
  single-check policy above. Keep the existing `test-and-build` entry; do not add
  `coworker`, `ci-merge-gate` or other status-check requirements without a new explicit owner
  instruction. Review the offline drift report before any future change.
- Re-run the protected main governance audit only once the App inputs are
  configured. The read-only audit is not native merge-control proof. Verify
  that unresolved threads and the original `test-and-build` check retain their
  existing merge behavior. Other CI checks are informational.
  Record the rule and source identity without secrets in the existing task note.
  No actual merge or production activation is authorized by this checklist.

## Staging work remains separately gated

An active native ruleset is **not** a license to provision paid worker
compute, recreate an old database, expose private keys, or turn on high
authority features. The PA-10 workflow additionally requires the
operator's explicit `PROVISION` dispatch, valid scoped staging
credentials, successful live database migration check, and an
approved spending boundary.

If an audit fails with "redacted bypass_actors", correct the GitHub
credential's **ruleset inspection access**. Do not change the code to
assume an empty bypass list or add an undocumented bypass actor. Restoring only
the original build check does not imply that failed or unrun tests passed.


## Day 1: reproducible, non-mutating ruleset drift evidence

The offline tool \`scripts/day1_ruleset_drift.py\` reports which specific
configuration requirements are missing from ruleset 27324410. It reads
previously captured GitHub JSON snapshots; it never contacts GitHub, creates
an App token, modifies a ruleset, approves a review, or exercises a merge.

From an administrator-approved session, capture fresh API readbacks into a
private directory (do not commit the files or print credentials):

\`\`\`bash
umask 077
gh api repos/rumman52/Shuddho/branches/main > /secure/day1/main-branch.json
gh api repos/rumman52/Shuddho/rulesets/27324410 > /secure/day1/main-ruleset.json
uv run --extra coworker python -m scripts.day1_ruleset_drift \
  --branch-json /secure/day1/main-branch.json \
  --ruleset-json /secure/day1/main-ruleset.json \
  --expected-main-sha "<exact-current-40-character-main-commit>" \
  --output /secure/day1/ruleset-drift.json
\`\`\`

The tool exits **1** for configuration drift, **2** for untrusted/malformed
input, and **0** only for a configuration *candidate*. Even a zero exit
prints \`qualified=false\`: administrator-authenticated effective-rule
inspection and protected GitHub App audit credentials remain separate evidence.
Only the original `test-and-build` check is required for merging. This is a diagnostic complement to
\`main_protection_audit.py\`, not an alternate release gate.

The compared policy is always loaded from the checked-in
\`infra/github/main-ruleset.json\` by default. The diagnostic rejects policies
with inconsistent review settings or checks beyond the original build entry. Inputs are bounded and output is
created once with private permissions. Never commit the captured
administrator readbacks or evidence files.

### Native configuration diagnostic: preserve matching inventory and details

The separate, read-only `scripts.v01_native_protection_audit.py` diagnostic
accepts administrator-observed branch protection and a captured ruleset inventory
with one detail file for each listed ID. For example, from an approved private
evidence directory:

```bash
python -m scripts.v01_native_protection_audit \
  --branch-protection-json /secure/native/protection.json \
  --rulesets-json /secure/native/rulesets.json \
  --ruleset-detail-json /secure/native/ruleset-27324410.json
```

Provide every detail from the actual captured inventory (including inherited
rules as applicable); capture all pages, never substitute an unrelated detail.
The tool rejects inconsistent, duplicate or missing IDs, malformed/ambiguous
JSON, oversized or linked evidence. Saved input raw SHA-256 digests accompany
the diagnostic: `branch_protection`, `ruleset_inventory`, and
`ruleset_details` keyed by the observed numeric ID. A details-only run remains
a diagnostic but is explicitly labelled `saved_details_only`, not a matched
inventory. The live GET-only path validates each returned detail against the
requested inventory ID, and continues to refuse a potentially truncated page.

A matched saved inventory is **only** a consistency check of the supplied
snapshots. It does not prove the capture is complete, current, administrator
authenticated, correctly applied or enforced; independent effective-rule and
native protection evidence remain separate. Additional CI checks are advisory. The diagnostic stays nonzero (2 for
blocked, 3 for a configuration candidate) and `enforcement_verified=false`.
It never changes a rule, approval, credential, branch, merge or deployment.
Keep raw administrator snapshots private.

### Authoritative audit: bind every active branch detail to its inventory

The existing `main_protection_audit.inspect_repository` read-only path now
validates the entire ruleset listing before selecting active branch entries.
Every listed ID must be a distinct positive integer, and every target and
enforcement state must be recognized. Disabled and unrelated tag/push policy
entries are not active branch candidates, but their IDs must still be unique.
Each fetched active branch detail must return the exact requested ID, target,
enforcement, and any source/source-type metadata present in the listing. A
mismatch fails the existing audit, including if another detail is otherwise
valid. This avoids portraying unrelated or inconsistent snapshots as the
checked native policy. It preserves the two existing policy modes and their
credential scoping. It does not prove native merge enforcement or permit an
actual merge, credential change, ruleset change, staging or pilot activation.
