"""Read-only FK lookup-plan evidence for an explicitly disposable PostgreSQL database.

This is a diagnostic, not an index recommendation or a release gate. It never
writes data, changes indexes, or queries an approved hosted/staging endpoint.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from urllib.parse import unquote, urlsplit

SCHEMA = "shuddho_coworker"
# Supabase performance-advisor snapshot, 2026-11-27T19:54:21Z.
FINDINGS = (
    ("cw_action_proposals", "cw_action_proposals_promoted_action_id_fkey"),
    ("cw_action_proposals", "cw_action_proposals_promotion_connection_id_fkey"),
    ("cw_agent_runs", "cw_agent_runs_workspace_id_fkey"),
    ("cw_browser_push_deliveries", "cw_browser_push_deliveries_subscription_id_fkey"),
    ("cw_conversation_messages", "cw_conversation_messages_conversation_id_owner_id_fkey"),
    ("cw_documents", "cw_documents_workspace_id_fkey"),
    ("cw_external_actions", "cw_external_actions_connection_id_fkey"),
    ("cw_fly_patch_proposals", "cw_fly_patch_proposals_project_id_owner_id_fkey"),
    ("cw_fly_patch_reviews", "cw_fly_patch_reviews_project_id_owner_id_fkey"),
    ("cw_fly_workspace_manifests", "cw_fly_workspace_manifests_project_id_owner_id_fkey"),
    ("cw_github_connect_attempts", "fk_cw_github_attempt_project_owner"),
    ("cw_github_repository_bindings", "fk_cw_github_binding_installation_owner"),
    ("cw_github_repository_bindings", "fk_cw_github_binding_project_owner"),
    ("cw_memory_proposals", "cw_memory_proposals_accepted_fact_id_fkey"),
    ("cw_model_attempts", "cw_model_attempts_owner_id_fkey"),
    ("cw_notifications", "cw_notifications_workspace_id_fkey"),
    ("cw_project_resources", "cw_project_resources_project_id_owner_id_fkey"),
    ("cw_restaurant_reservation_intents", "fk_cw_restaurant_reservation_intents_transaction_owner"),
    ("cw_shopping_cart_intents", "fk_cw_shopping_cart_intents_transaction_owner"),
    ("cw_shopping_cart_verifications", "fk_cw_shopping_cart_verifications_transaction_owner"),
    ("cw_shopping_checkout_bindings", "fk_cw_shopping_checkout_bindings_transaction_owner"),
    ("cw_shopping_checkout_bindings", "fk_cw_shopping_checkout_bindings_verification"),
    ("cw_tasks", "cw_tasks_workspace_id_fkey"),
    ("cw_transaction_events", "fk_cw_transaction_events_transaction_owner"),
    ("cw_transaction_execution_links", "fk_cw_transaction_execution_links_transaction_owner"),
    ("cw_transaction_reconciliation_evidence", "fk_cw_transaction_reconciliation_transaction_owner"),
    ("cw_transaction_revisions", "fk_cw_transaction_revisions_transaction_owner"),
    ("cw_transaction_terms", "fk_cw_transaction_terms_transaction_owner"),
    ("cw_travel_booking_bindings", "fk_cw_travel_booking_bindings_transaction_owner"),
    ("cw_travel_booking_bindings", "fk_cw_travel_booking_bindings_verification"),
    ("cw_travel_quote_intents", "fk_cw_travel_quote_intents_transaction_owner"),
    ("cw_travel_quote_verifications", "fk_cw_travel_quote_verifications_transaction_owner"),
)


def connection_parameters(url: str) -> dict:
    error = "FK plan evidence requires a disposable loopback PostgreSQL test database"
    try:
        # urlsplit silently strips some control characters. Never let a malformed
        # operator-supplied URL select a different disposable database or port.
        if re.search(r"[\x00-\x20\x7f]", url):
            raise ValueError(error)
        parsed = urlsplit(url)
        port = parsed.port
        if port == 0 or parsed.netloc.rsplit("@", 1)[-1].endswith(":"):
            raise ValueError(error)
        port = 5432 if port is None else port
        database = unquote(parsed.path.removeprefix("/"))
        username = unquote(parsed.username or "")
        password = unquote(parsed.password) if parsed.password is not None else None
        if (
            parsed.scheme != "postgresql+psycopg"
            or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or "?" in url or "#" in url
            or not username or password is None
            or "\x00" in username or "\x00" in password
            or not re.fullmatch(r"(?:[a-z][a-z0-9_]*_test|day2_dual_0071_[0-9a-f]{20})", database)
        ):
            raise ValueError(error)
        host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
        return {
            "host": host, "hostaddr": host, "port": port, "dbname": database,
            "user": username, "password": password,
            "connect_timeout": 5, "sslmode": "disable",
            "options": "-c statement_timeout=5000 -c lock_timeout=1000 -c search_path=pg_catalog",
        }
    except (AttributeError, TypeError, ValueError):
        raise ValueError(error) from None


def summarize_plan(raw: object) -> dict:
    error = "EXPLAIN did not return a complete measured plan"
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
        raise ValueError(error)
    envelope = raw[0]
    root = envelope.get("Plan")
    if not isinstance(root, dict):
        raise ValueError(error)

    def number(value, *, integer=False):
        if type(value) not in (int, float) or (integer and type(value) is not int):
            raise ValueError(error)
        if not math.isfinite(value) or value < 0:
            raise ValueError(error)
        return value

    nodes = []
    pending = [root]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict) or not isinstance(node.get("Node Type"), str):
            raise ValueError(error)
        nodes.append(node["Node Type"])
        children = node.get("Plans", [])
        if not isinstance(children, list):
            raise ValueError(error)
        pending.extend(reversed(children))
    if root.get("Actual Loops") != 1:
        raise ValueError(error)
    return {
        "execution_ms": number(envelope.get("Execution Time")),
        "planning_ms": number(envelope.get("Planning Time")),
        "actual_rows": number(root.get("Actual Rows")),
        "shared_hit_blocks": number(root.get("Shared Hit Blocks"), integer=True),
        "shared_read_blocks": number(root.get("Shared Read Blocks"), integer=True),
        "node_types": nodes,
    }


def measure_task_context(db) -> dict:
    """Repeat the owner-scoped prior-task query from context.py, not an FK-only lookup."""
    result = {"query_id": "task_context_prior_tasks_v1", "repeat_count": 0}
    sample = db.execute(
        "SELECT owner_id, workspace_id, agent_run_id FROM shuddho_coworker.cw_tasks "
        "WHERE agent_run_id IS NOT NULL ORDER BY id LIMIT 1"
    ).fetchone()
    if sample is None:
        return {**result, "status": "unavailable_no_run_context"}
    statement = (
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM shuddho_coworker.cw_tasks "
        "WHERE owner_id = %s AND workspace_id = %s "
        "AND (agent_run_id IS NULL OR agent_run_id <> %s) "
        "AND state IN ('completed', 'needs_input') ORDER BY updated_at DESC LIMIT 12"
    )
    measurements = [summarize_plan(db.execute(statement, sample).fetchone()[0]) for _ in range(3)]
    counts = [row["actual_rows"] for row in measurements]
    if any(count != int(count) or count > 12 for count in counts) or len(set(counts)) != 1:
        raise ValueError("Inconsistent or impossible task context row counts")
    return {**result, "status": "measured", "repeat_count": len(measurements),
            "measurements": measurements}


def measure_conversation_workload(db) -> dict:
    """Measure message pagination and bounded reply history on one active conversation."""
    result = {"query_id": "conversation_message_reads_v1", "repeat_count": 0}
    sample = db.execute(
        "SELECT owner_id, id, message_sequence FROM shuddho_coworker.cw_conversations "
        "WHERE deleted IS FALSE AND message_sequence > 0 ORDER BY id LIMIT 1"
    ).fetchone()
    if sample is None:
        return {**result, "status": "unavailable_no_conversation_context"}
    owner, conversation, sequence = sample
    if type(sequence) is not int or sequence <= 0:
        raise ValueError("Invalid conversation sequence")
    prefix = (
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * "
        "FROM shuddho_coworker.cw_conversation_messages "
        "WHERE owner_id = %s AND conversation_id = %s AND "
    )
    page = prefix + "sequence > %s ORDER BY sequence ASC LIMIT %s"
    history = prefix + "sequence <= %s ORDER BY sequence DESC LIMIT 13"
    cases = {}
    for name, statement, tail, maximum in (
        ("first_page", page, (0, 100), 100),
        ("late_page", page, (max(0, sequence - 10), 20), 10),
        ("exhausted_page", page, (sequence, 100), 0),
        ("reply_history", history, (sequence,), 13),
    ):
        measurements = [summarize_plan(db.execute(statement, (owner, conversation, *tail)).fetchone()[0])
                        for _ in range(3)]
        counts = [row["actual_rows"] for row in measurements]
        if any(count != int(count) or count > maximum for count in counts) or len(set(counts)) != 1:
            raise ValueError("Inconsistent or impossible conversation workload row counts")
        cases[name] = {"repeat_count": len(measurements), "measurements": measurements}
    return {**result, "status": "measured", "repeat_count": sum(c["repeat_count"] for c in cases.values()),
            "cases": cases}


def measure_project_push_workload(db) -> dict:
    """Measure project-detail links and pending Browser Push candidate reads."""
    result = {"query_id": "project_resource_browser_push_reads_v1", "repeat_count": 0}
    project_sample = db.execute(
        "SELECT r.project_id, r.owner_id FROM shuddho_coworker.cw_project_resources AS r "
        "JOIN shuddho_coworker.cw_projects AS p ON p.id = r.project_id AND p.owner_id = r.owner_id "
        "WHERE p.deleted IS FALSE "
        "ORDER BY r.project_id, r.resource_type, r.resource_id LIMIT 1"
    ).fetchone()
    if project_sample is None:
        return {**result, "status": "unavailable_no_project_resource_context"}

    # Keep the retry ceiling tied to the production repository constant.
    from services.coworker.models import utcnow
    from services.coworker.notification_repository import NotificationRepository
    max_attempts = NotificationRepository.BROWSER_PUSH_MAX_ATTEMPTS
    now = utcnow()
    push_sample = db.execute(
        "SELECT d.id FROM shuddho_coworker.cw_browser_push_deliveries AS d "
        "JOIN shuddho_coworker.cw_browser_push_subscriptions AS s ON s.id = d.subscription_id "
        "JOIN shuddho_coworker.cw_notifications AS n ON n.id = d.notification_id "
        "JOIN shuddho_coworker.cw_accounts AS a ON a.id = d.owner_id "
        "WHERE d.state = %s AND d.attempts < %s "
        "AND (d.lease_until IS NULL OR d.lease_until < %s) "
        "ORDER BY d.created_at LIMIT 1",
        ("pending", max_attempts, now),
    ).fetchone()
    if push_sample is None:
        return {**result, "status": "unavailable_no_pending_delivery_context"}
    project_statement = (
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * "
        "FROM shuddho_coworker.cw_project_resources "
        "WHERE project_id = %s AND owner_id = %s "
        "ORDER BY resource_type, resource_id"
    )
    project_measurements = [
        summarize_plan(db.execute(project_statement, project_sample).fetchone()[0])
        for _ in range(3)
    ]
    project_counts = [row["actual_rows"] for row in project_measurements]
    if (any(count != int(count) or count > 1000 for count in project_counts)
            or len(set(project_counts)) != 1):
        raise ValueError("Inconsistent or impossible project resource row counts")

    push_statement = (
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT d.*, s.*, n.*, a.* "
        "FROM shuddho_coworker.cw_browser_push_deliveries AS d "
        "JOIN shuddho_coworker.cw_browser_push_subscriptions AS s ON s.id = d.subscription_id "
        "JOIN shuddho_coworker.cw_notifications AS n ON n.id = d.notification_id "
        "JOIN shuddho_coworker.cw_accounts AS a ON a.id = d.owner_id "
        "WHERE d.state = %s AND d.attempts < %s "
        "AND (d.lease_until IS NULL OR d.lease_until < %s) "
        "ORDER BY d.created_at LIMIT %s"
    )
    push_measurements = [
        summarize_plan(db.execute(push_statement, ("pending", max_attempts, now, 20)).fetchone()[0])
        for _ in range(3)
    ]
    push_counts = [row["actual_rows"] for row in push_measurements]
    if (any(count != int(count) or count > 20 for count in push_counts)
            or len(set(push_counts)) != 1):
        raise ValueError("Inconsistent or impossible browser push row counts")

    return {
        **result,
        "status": "measured",
        "repeat_count": 6,
        "browser_push_locking_clause_measured": False,
        "cases": {
            "project_resource_links": {
                "repeat_count": 3, "measurements": project_measurements,
            },
            "browser_push_pending_candidates": {
                "repeat_count": 3, "measurements": push_measurements,
            },
        },
    }



def measure_fk_fanout_workload(db, sql, table: str, columns: list[str]) -> dict:
    """Measure deterministic low/median/high child-key fan-out without returning keys."""
    result = {
        "query_id": "fk_child_key_fanout_v1",
        "repeat_count": 0,
        "sample_strategy": "low_median_high_child_fanout",
    }
    if not isinstance(columns, list) or not columns or any(
        not isinstance(column, str) or not column for column in columns
    ):
        raise ValueError("Invalid FK fan-out columns")

    identifiers = [sql.Identifier(column) for column in columns]
    key_sql = sql.SQL(", ").join(identifiers)
    reverse_key_sql = sql.SQL(", ").join(sql.SQL("{} DESC").format(column) for column in identifiers)
    relation = sql.Identifier(SCHEMA, table)
    predicate = sql.SQL(" AND ").join(
        sql.SQL("{} IS NOT NULL").format(column) for column in identifiers
    )
    grouped = sql.SQL("""
        WITH grouped AS (
            SELECT {keys}, COUNT(*)::bigint AS child_rows
            FROM {relation}
            WHERE {predicate}
            GROUP BY {keys}
        ),
        ranked AS (
            SELECT {keys}, child_rows,
                   ROW_NUMBER() OVER (ORDER BY child_rows ASC, {keys}) AS low_rank,
                   ROW_NUMBER() OVER (ORDER BY child_rows DESC, {reverse_keys}) AS high_rank,
                   COUNT(*) OVER () AS distinct_key_count,
                   CAST(SUM(child_rows) OVER () AS bigint) AS nonnull_child_rows
            FROM grouped
        )
        SELECT {keys}, child_rows, distinct_key_count, nonnull_child_rows,
               CASE
                   WHEN low_rank = 1 THEN 'low'
                   WHEN low_rank = (distinct_key_count + 1) / 2 THEN 'median'
                   WHEN high_rank = 1 THEN 'high'
               END AS bucket
        FROM ranked
        WHERE low_rank = 1
           OR low_rank = (distinct_key_count + 1) / 2
           OR high_rank = 1
        ORDER BY low_rank
    """).format(keys=key_sql, reverse_keys=reverse_key_sql, relation=relation, predicate=predicate)
    rows = db.execute(grouped).fetchall()
    if not rows:
        return {**result, "status": "unavailable_no_nonnull_child_keys"}

    key_count = len(columns)
    if not isinstance(rows[0], (tuple, list)) or len(rows[0]) != key_count + 4:
        raise ValueError("Invalid FK fan-out sample shape")
    distinct_key_count = rows[0][key_count + 1]
    nonnull_child_rows = rows[0][key_count + 2]
    if (type(distinct_key_count) is not int or distinct_key_count < 1
            or type(nonnull_child_rows) is not int or nonnull_child_rows < distinct_key_count):
        raise ValueError("Invalid FK fan-out cardinalities")
    if distinct_key_count < 3:
        return {
            **result,
            "status": "unavailable_insufficient_distinct_keys",
            "distinct_key_count": distinct_key_count,
            "nonnull_child_rows": nonnull_child_rows,
        }
    if len(rows) != 3:
        raise ValueError("FK fan-out did not produce three distinct buckets")

    selected = {}
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != key_count + 4:
            raise ValueError("Invalid FK fan-out sample shape")
        sample_key = tuple(row[:key_count])
        child_rows, row_key_count, row_total, bucket = row[key_count:]
        if (any(value is None for value in sample_key)
                or type(child_rows) is not int or child_rows < 1
                or row_key_count != distinct_key_count
                or row_total != nonnull_child_rows
                or bucket not in {"low", "median", "high"}
                or bucket in selected):
            raise ValueError("Invalid or inconsistent FK fan-out sample")
        selected[bucket] = {"key": sample_key, "child_rows": child_rows}
    if set(selected) != {"low", "median", "high"}:
        raise ValueError("FK fan-out buckets are incomplete")
    sample_keys = [selected[name]["key"] for name in ("low", "median", "high")]
    if any(sample_keys[i] == sample_keys[j] for i in range(3) for j in range(i + 1, 3)):
        raise ValueError("FK fan-out buckets must use distinct child keys")
    counts = [selected[name]["child_rows"] for name in ("low", "median", "high")]
    if counts != sorted(counts) or nonnull_child_rows < sum(counts):
        raise ValueError("Invalid FK fan-out ordering or total")

    equality = sql.SQL(" AND ").join(
        sql.SQL("{} = %s").format(column) for column in identifiers
    )
    statement = sql.SQL(
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT 1 FROM {} WHERE {}"
    ).format(relation, equality)
    samples = {}
    for name in ("low", "median", "high"):
        sample = selected[name]
        measurements = []
        for _ in range(3):
            raw = db.execute(statement, sample["key"]).fetchone()
            if not isinstance(raw, (tuple, list)) or len(raw) != 1:
                raise ValueError("EXPLAIN did not return a complete FK fan-out plan")
            measurement = summarize_plan(raw[0])
            if measurement["actual_rows"] != sample["child_rows"]:
                raise ValueError("FK fan-out plan row count does not match grouped child count")
            measurements.append(measurement)
        samples[name] = {
            "child_rows": sample["child_rows"],
            "repeat_count": len(measurements),
            "measurements": measurements,
        }

    return {
        **result,
        "status": "measured",
        "distinct_key_count": distinct_key_count,
        "nonnull_child_rows": nonnull_child_rows,
        "repeat_count": sum(sample["repeat_count"] for sample in samples.values()),
        "samples": samples,
    }


def collect(url: str, *, application_workload: bool = False, conversation_workload: bool = False, project_push_workload: bool = False, fanout_workload: bool = False) -> dict:
    params = connection_parameters(url)  # Reject unsafe endpoints before importing or connecting.
    import psycopg
    from psycopg import sql

    findings = []
    workload = None
    conversation_report = None
    project_push_report = None
    fanout_findings = []
    with psycopg.connect(**params) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        version = db.execute("SHOW server_version_num").fetchone()[0]
        if not isinstance(version, str) or not re.fullmatch(r"(?:17|18)[0-9]{4}", version):
            raise ValueError("FK plan evidence requires PostgreSQL 17 or 18")
        revision = db.execute("SELECT version_num FROM shuddho_coworker.cw_alembic_version ORDER BY version_num").fetchall()
        if revision != [("0074_chat_access_and_capacity",)]:
            raise ValueError("FK plan evidence requires single schema head 0074_chat_access_and_capacity")
        for table, constraint in FINDINGS:
            entry = {"table": table, "constraint": constraint}
            columns = None
            try:
                # Nested transactions are savepoints. A timeout in one probe cannot
                # turn a later missing measurement into a measured zero.
                with db.transaction():
                    catalog = db.execute("""
                        SELECT array_agg(a.attname::text ORDER BY k.ord), c.reltuples::bigint
                        FROM pg_catalog.pg_constraint f
                        JOIN pg_catalog.pg_class c ON c.oid = f.conrelid
                        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                        CROSS JOIN LATERAL unnest(f.conkey) WITH ORDINALITY AS k(attnum, ord)
                        JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
                        WHERE n.nspname = %s AND c.relname = %s AND f.conname = %s AND f.contype = 'f'
                        GROUP BY c.oid, c.reltuples
                    """, (SCHEMA, table, constraint)).fetchone()
                    if catalog is None:
                        entry["status"] = "constraint_missing"
                    else:
                        columns, row_estimate = catalog
                        entry["columns"] = columns
                        entry["table_rows_estimate"] = row_estimate if row_estimate >= 0 else None
                        identifiers = [sql.Identifier(column) for column in columns]
                        relation = sql.Identifier(SCHEMA, table)
                        predicate = sql.SQL(" AND ").join(sql.SQL("{} IS NOT NULL").format(c) for c in identifiers)
                        sample = db.execute(sql.SQL("SELECT {} FROM {} WHERE {} LIMIT 1").format(
                            sql.SQL(", ").join(identifiers), relation, predicate,
                        )).fetchone()
                        if sample is None:
                            entry["status"] = "unavailable_no_nonnull_child_key"
                        else:
                            equality = sql.SQL(" AND ").join(sql.SQL("{} = %s").format(c) for c in identifiers)
                            plan = db.execute(sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT 1 FROM {} WHERE {}").format(
                                relation, equality,
                            ), sample).fetchone()[0]
                            entry["measurement"] = summarize_plan(plan)
                            entry["status"] = "measured"
            except psycopg.Error as exc:
                entry["status"] = "unavailable_query_error"
                entry["sqlstate"] = exc.sqlstate
            except ValueError:
                entry["status"] = "unavailable_invalid_plan"
            findings.append(entry)
            if fanout_workload:
                fanout_entry = {"table": table, "constraint": constraint, "repeat_count": 0}
                if columns is None:
                    fanout_entry["status"] = (
                        "constraint_missing" if entry.get("status") == "constraint_missing"
                        else "unavailable_catalog"
                    )
                    if entry.get("sqlstate"):
                        fanout_entry["sqlstate"] = entry["sqlstate"]
                else:
                    try:
                        with db.transaction():
                            fanout_entry.update(measure_fk_fanout_workload(db, sql, table, columns))
                    except psycopg.Error as exc:
                        fanout_entry.update({"status": "unavailable_query_error", "sqlstate": exc.sqlstate})
                    except ValueError:
                        fanout_entry["status"] = "unavailable_invalid_plan"
                fanout_findings.append(fanout_entry)
        if application_workload:
            unavailable = {"query_id": "task_context_prior_tasks_v1", "repeat_count": 0}
            try:
                with db.transaction():
                    workload = measure_task_context(db)
            except psycopg.Error as exc:
                workload = {**unavailable, "status": "unavailable_query_error", "sqlstate": exc.sqlstate}
            except ValueError:
                workload = {**unavailable, "status": "unavailable_invalid_plan"}
        if conversation_workload:
            unavailable = {"query_id": "conversation_message_reads_v1", "repeat_count": 0}
            try:
                with db.transaction():
                    conversation_report = measure_conversation_workload(db)
            except psycopg.Error as exc:
                conversation_report = {**unavailable, "status": "unavailable_query_error", "sqlstate": exc.sqlstate}
            except ValueError:
                conversation_report = {**unavailable, "status": "unavailable_invalid_plan"}
        if project_push_workload:
            unavailable = {"query_id": "project_resource_browser_push_reads_v1", "repeat_count": 0}
            try:
                with db.transaction():
                    project_push_report = measure_project_push_workload(db)
            except psycopg.Error as exc:
                project_push_report = {**unavailable, "status": "unavailable_query_error", "sqlstate": exc.sqlstate}
            except ValueError:
                project_push_report = {**unavailable, "status": "unavailable_invalid_plan"}
    report = {
        "schema_version": 1,
        "advisor_snapshot_utc": "2026-11-27T19:54:21Z",
        "scope": "disposable_fk_equality_probe_not_workload_qualification",
        "postgres_version_num": version,
        "schema_revisions": [row[0] for row in revision],
        "finding_count": len(findings),
        "measured_count": sum(row["status"] == "measured" for row in findings),
        "findings": findings,
        "index_changes_authorized": False,
    }
    if application_workload:
        report["task_context_workload"] = workload
    if conversation_workload:
        report["conversation_workload"] = conversation_report
    if project_push_workload:
        report["project_push_workload"] = project_push_report
    if fanout_workload:
        fanout_measured = sum(row["status"] == "measured" for row in fanout_findings)
        report["fk_fanout_workload"] = {
            "query_id": "fk_child_key_fanout_v1",
            "status": "measured" if fanout_measured == len(FINDINGS) else "incomplete",
            "representative_workload_confirmed": False,
            "write_cost_measured": False,
            "lock_cost_measured": False,
            "finding_count": len(FINDINGS),
            "measured_count": fanout_measured,
            "repeat_count": sum(row.get("repeat_count", 0) for row in fanout_findings),
            "findings": fanout_findings,
            "index_changes_authorized": False,
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-confirmed", action="store_true", required=True)
    parser.add_argument("--application-workload", action="store_true",
                        help="Also measure the owner-scoped prior-task query three times")
    parser.add_argument("--conversation-workload", action="store_true",
                        help="Measure conversation pagination and bounded reply history")
    parser.add_argument("--project-push-workload", action="store_true",
                        help="Measure project-resource links and pending Browser Push candidates")
    parser.add_argument("--fanout-workload", action="store_true",
                        help="Measure low/median/high FK child-key fan-out on the disposable database")
    args = parser.parse_args()
    try:
        options = {
            "application_workload": args.application_workload,
            "conversation_workload": args.conversation_workload,
            "project_push_workload": args.project_push_workload,
        }
        if args.fanout_workload:
            options["fanout_workload"] = True
        result = collect(os.environ.get("SHUDDHO_TEST_POSTGRES_URL", ""), **options)
    except Exception:
        # Never echo a connection URL, database error, or bound key.
        print("FK plan collection failed; inspect the disposable test environment.", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, allow_nan=False))
    complete = result["measured_count"] == result["finding_count"]
    if args.application_workload:
        complete = complete and result["task_context_workload"]["status"] == "measured"
    if args.conversation_workload:
        complete = complete and result["conversation_workload"]["status"] == "measured"
    if args.project_push_workload:
        complete = complete and result["project_push_workload"]["status"] == "measured"
    if args.fanout_workload:
        complete = complete and result["fk_fanout_workload"]["status"] == "measured"
    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
