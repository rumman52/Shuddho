# Rukh-05: complete missing rollback-mode drain checks

Pass B5 requires actual completion, not just an observed disabled flag.
The existing completion validator registered runtime-v3, Agent browser
read, Agent sandbox tool and personal-transactions rollback modes, but
their drain rules previously fell through to the unresolved-action gate.

The same cohort-scoped ledger now requires:

- Runtime-v3 rollback: no active Agent runs, undelivered Agent outbox,
  active browser sessions or active sandbox sessions.
- Agent browser read rollback: no active Agent runs, undelivered Agent
  outbox or active browser sessions.
- Agent sandbox tool rollback: no active Agent runs, undelivered Agent
  outbox or active sandbox sessions.
- Personal-transactions rollback: no active provider actions, and retain
  the existing unresolved-outcome gate. No transaction is retried.

The counters deliberately remain cohort-wide and conservative until
narrower per-capability resource attribution is independently reviewed.
They do not include accounts outside the controlled cohort. Unknown
rollback mode names are rejected before reading the database.

Disposable local fixtures verify active work and outbox fencing, resource
session drain, unresolved actions, and owner/cohort separation. No live
worker, transaction, browser, provider or staging mutation was performed.

Verification: frozen Coworker dependencies synced; nine negative checks
reproduced before the patch; 14 rollback tests passed after it. Exact
final tree broad qualification: 1,910 tests passed, zero skips/failures/
errors; all 15 mandatory module gates passed.
