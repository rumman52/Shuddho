# Rukh-05: immutable rollback completion evidence

Pass B5/B6 requires the existing rollback validator to preserve authentic
original evidence. The rollback completion exporter previously parsed
operator status and then re-opened both source files to hash them. A file
replacement between validation and hashing could bind a different receipt.
It also accepted future-dated status, ambiguous duplicate JSON keys, and
allowed its output to overwrite original evidence with default file mode.

The existing bounded strict evidence reader now parses and hashes each
source snapshot once, rejects a supplied rollout that differs from the
snapshot, and checks status chronology before querying drain counts.
Use the existing write-once private evidence writer for the result
(mode 0600); output aliases or pre-existing receipts are rejected.
No drain policy, capability switch, or hosted operation was changed.

Verification uses synthetic files, mocked read-only collection for
snapshot tests, and the existing disposable local rollback tests.
The exporter cannot independently authenticate its source or replace
actual operated rollback evidence.

Verification: frozen Coworker dependencies synced; all eight new regression
checks reproduced red before changes; 13 rollback tests passed green.
Broad qualification: 1,909 passed with zero skips, failures or errors;
all 15 mandatory-module gates passed.
