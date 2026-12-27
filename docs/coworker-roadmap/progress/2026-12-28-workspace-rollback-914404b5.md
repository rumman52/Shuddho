# Restore the Rukh workspace and automatic workflows

## Scope

Revert #1231 and #1230, in that order, on `revert/restore-rukh-workspace-1230-1231` from `main` at `ca37f2cb0183e4ac874c195c6507166f77f9909d`. The live domain served the temporary chat from `ef7ebfaa` before this rollback. Both changes are included at the owner's request.

The [rollback commit](https://github.com/rumman52/Shuddho/commit/914404b5a5d8a99cc796c1d08ef897aeb7896fb3) restores all 29 affected paths to `7e73a1fa7967156a67c3a6c19137128a49a95eda`. Only this task note follows it. The previous workspace router handles direct visits again. The temporary chat entry, both serverless chat handlers and their build configuration are removed. No data migration, provider call, secret change or backend release is needed. Account access still depends on the public authentication configuration.

CI runs on pull requests and main pushes. Refresh next PR can update one eligible branch. Both Vercel configurations enable Git deployment only from main and retain the existing backend rewrite. Required checks in GitHub repository settings are independent of these files. To undo the rollback, revert the rollback PR through review and verify the resulting deployment.

## Completion evidence

| Level | Evidence before merge |
| --- | --- |
| Implemented | The rollback tree matches `803b4f9da0f2140c241a2931643bc27a49e5571f` exactly. |
| Local verification | Clean npm install and builds of all three frontends passed. Web workspace, Writing and Coworker passed 497, 76 and 4 tests. The frontend boundary, repository configuration and affected CI suites passed 295 tests. |
| Browser verification | Chromium passed 8 authentication, 2 navigation and 10 Writing cases with test identities and simulated services. No hosted login was tested. |
| Hosted verification | Record CI and deployment evidence on the PR. Confirm the live manifest matches the merged revision and the home page shows workspace links. No broader production qualification is claimed. |
