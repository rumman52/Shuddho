# CW-19 staging backup comparison

## Task contract

- Verify that the original 0070 schema survives pg_dump and an isolated pg_restore before any staged upgrade.
- Base branch `main` at `22bd843e2b1ee7743f8e325a39761f5873078163`. Work branch `fix/staging-postgres-restore-comparison-20261228`.
- Existing interfaces are `scripts.staging_postgres_backup.inventory` and `catalog_schema_sha256`. Changes are confined to `scripts/staging_postgres_schema_digest.py`, `tests/test_staging_postgres_backup.py` and this note.
- A disposable PostgreSQL 17.12 restore reproduced a false mismatch. The runtime role's search path changed how PostgreSQL printed 169 foreign keys and one trigger. PostgreSQL also moved a varchar array cast onto its individual elements in nine CHECK constraints.
- Render names under a transaction-local catalog search path. Normalize only the simple literal membership check that PostgreSQL rewrites. Keep the column, ordered values, validation state and other catalog metadata. The receipt format is unchanged. Recompute both sides with the same code and preserve earlier archives separately.
- Require full inventory equality, preserve the caller's search path, and reject changes to allowed values even with unchanged rows. Keep existing deadlines, access checks, encryption and artifact verification. The manual migration remains gated on a verified original backup, stopped writers, qualified main, protected credentials and approval.
- Revert the source patch if necessary. Do not rewrite any backup, stamp a schema version, migrate a hosted database or deploy a service as part of this change.

## Completion evidence

| Level | Status | Evidence |
| --- | --- | --- |
| Implemented | Local | Real 0070 migration history with an isolated dump, restore and changed-constraint test |
| Repository verification | Pending | Check the draft PR for CI against its published commit |
| Staging verification | Pending | Requires a new protected backup run |
| Production qualification | Outside scope | No deployment |
| Activation | No | No hosted writes |

- Local focused tests passed across backup, source checks, migration alignment, attestation and acceptance (484), object backup (41), and dual migration paths plus CI contract (27). The local environment rejected Unix socket creation, so a test harness launched disposable password-protected PostgreSQL 17 servers on loopback. The checked-in fixture continues to use private sockets in CI.
- In an independent disposable rehearsal the runtime rejected 0070, the original 84 tables matched after restore, and the runtime verified 0075_document_lifecycle with 88 tables after the upgrade.
- After review, merge and successful main CI, keep staging writers stopped, run BACKUP_ONLY and retain the encrypted artifact and passphrase separately. Only then consider the protected BACKUP_AND_MIGRATE run while still at 0070. Never rerun the original migration blindly after a partial failure.
