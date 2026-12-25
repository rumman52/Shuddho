# CW-20: Exact-release read-only database qualification

- Objective: Close the Rukh-05 B2/B5 false-ready database gate. A reachable old migration version is not a production-qualified schema.
- Base: `937fb36d19be5b8509a18d09e2290f7dc6f14179`; branch `work/rukh05-exact-database-probe`.
- Initial regression: the existing staging probe accepted a nonempty older revision, an unrecognized revision, and a numeric TLS value. It also did not request a read-only transaction or schema-qualify the migration table.
- Implementation: require the single repository head and frozen schema contract; read the qualified Alembic table in one repeatable-read, read-only TLS transaction. Refuse stale, unknown, multiple or missing migration revisions.
- Additive database-only mode: explicitly approve staging, validate both original and effective approved Supabase session-pooler runtime-role URL with verified TLS, validate exact Day 10 rollout and source reference, verify authenticated role/database, retain actual failed readbacks and atomically save private release-bound evidence without overwriting previous files.
- No identity, storage, model or Temporal credentials/calls are required in database-only mode. Existing composite probing remains available with stricter database qualification. No queries were issued against real hosted data.
- Operator must independently verify candidate deployment-to-database binding and release approvals; this is not a migration operation or evidence of API/worker parity.
- Tests: four initial red cases reproduced; 27 final focused cases and mandatory module gate passed. Broader exact-tree qualification tests and exact-head GitHub CI are recorded on the PR.

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Repository-verified | Source tests; exact-head CI required |
| Staging-verified | No |
| Production-qualified | NO-GO |
| Activated | No |

Next: Once separately authorized, apply and verify schema migration/worker parity in approved staging and collect the fresh read-only receipt, rather than treating historical 0070 connectivity as equivalent to 0073.
