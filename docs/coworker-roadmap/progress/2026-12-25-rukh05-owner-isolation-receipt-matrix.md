# Rukh-05: individual synthetic owner-isolation receipts

Pass B5: Day 10's separate owner-isolation proof previously accepted only
summary booleans. An unavailable service denying everyone could be mistaken
for successful isolation.

The existing proof reader requires a complete `case_receipts` matrix for
the two distinct synthetic owners and all declared resource classes
(including documents, memory, artifacts and activity). For four resource
classes this is 16 individual observations: eight positive own-owner
controls and eight denied cross-owner controls in both directions.
Each row binds the release, revision and rollout digest, the actor,
resource owner and resource type, expected allowed/denied outcome, a
boolean false unauthorized-mutation verdict, observation timestamp and
unique private trace SHA-256. Summaries alone, incomplete or duplicated
matrices, alias owners, invalid results and late evidence cannot qualify.

The legacy summary fields remain required. Authentic independent operation
and trace authentication outside the checkout are still mandatory; the
test matrix is synthetic and does not establish live service behavior.
No real access, provider invocation, staging change or activation occurred.

Verification: frozen Coworker dependencies synced, eleven negative cases
reproduced before the change; 17 focused checks passed after the fix.
Following an upstream merge, fast-forwarded to the new main and reran
the broad qualification suite: 1,848 passed, zero skips/failures/errors;
all 13 mandatory-module gates passed. The positive fixture holds all 16
individual controls and remains eligible for review.
