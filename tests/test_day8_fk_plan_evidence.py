import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from scripts import day8_fk_plan_evidence as evidence
from scripts.day8_fk_plan_evidence import FINDINGS, collect, connection_parameters, summarize_plan


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://u:p@db.supabase.co/staging_test",
    "postgresql+psycopg://u:p@localhost/postgres",
    "postgresql+psycopg://u:p@localhost/production",
    "postgresql+psycopg://u:p@localhost/staging_test?host=db.supabase.co",
    "postgresql+psycopg://u:p@localhost/staging_test?hostaddr=10.0.0.1",
    "postgresql+psycopg://u:p@localhost/staging_test?service=remote",
    "postgresql+psycopg://u:p@localhost/staging_test?options=-c%20transaction_read_only=off",
    "postgresql+psycopg://u:p@127.0.0.2/staging_test",
    "sqlite:///staging_test",
    "postgresql+psycopg://u:p@localhost:0/staging_test",
    "postgresql+psycopg://u:p@localhost:/staging_test",
    "postgresql+psycopg://u:p@[::1]:/staging_test",
    "postgresql+psycopg://u:p@local\thost:5432/staging_test",
    "postgresql+psycopg://u:p@localhost:5432/staging_\ntest",
    "postgresql+psycopg://u:p@localhost:54\r32/staging_test",
    " postgresql+psycopg://u:p@localhost/staging_test",
    "postgresql+psycopg://u%00:p@localhost/staging_test",
    "postgresql+psycopg://u:p%00@localhost/staging_test",
])
def test_reject_unsafe_connections(url):
    with pytest.raises(ValueError, match="disposable loopback"):
        connection_parameters(url)


def test_loopback_address_and_database_are_explicit():
    params = connection_parameters("postgresql+psycopg://u:p@localhost:5432/shuddho_coworker_test")
    assert params["hostaddr"] == "127.0.0.1"
    assert params["host"] == "127.0.0.1"
    assert params["dbname"] == "shuddho_coworker_test"
    assert params["port"] == 5432
    assert params["connect_timeout"] == 5
    assert "statement_timeout" in params["options"]


@pytest.mark.parametrize("host,port,expected_host,expected_port", [
    ("localhost", "", "127.0.0.1", 5432),
    ("127.0.0.1", ":15432", "127.0.0.1", 15432),
    ("[::1]", "", "::1", 5432),
    ("[::1]", ":15432", "::1", 15432),
])
def test_valid_disposable_target_preserves_port_and_encoded_credentials(host, port, expected_host, expected_port):
    params = connection_parameters(f"postgresql+psycopg://u:p%40%20x@{host}{port}/staging_test")
    assert params["host"] == params["hostaddr"] == expected_host
    assert params["port"] == expected_port
    assert params["password"] == "p@ x"


def test_advisor_inventory_is_exactly_32_unique_named_constraints():
    assert len(FINDINGS) == len(set(FINDINGS)) == 32
    assert ("cw_tasks", "cw_tasks_workspace_id_fkey") in FINDINGS
    assert ("cw_conversation_messages", "cw_conversation_messages_conversation_id_owner_id_fkey") in FINDINGS


def test_measured_plan_is_reduced_to_non_sensitive_metrics():
    raw = [{"Planning Time": 0.2, "Execution Time": 0.3, "Plan": {
        "Node Type": "Bitmap Heap Scan", "Actual Rows": 5, "Actual Loops": 1,
        "Shared Hit Blocks": 2, "Shared Read Blocks": 0,
        "Filter": "owner_id = 'synthetic-private-marker'",
        "Plans": [{"Node Type": "Bitmap Index Scan", "Index Cond": "synthetic-private-marker"}],
    }}]
    result = summarize_plan(raw)
    assert result == {
        "execution_ms": 0.3, "planning_ms": 0.2, "actual_rows": 5,
        "shared_hit_blocks": 2, "shared_read_blocks": 0,
        "node_types": ["Bitmap Heap Scan", "Bitmap Index Scan"],
    }
    assert "synthetic-private-marker" not in str(result)


@pytest.mark.parametrize("bad", [None, [], [{}], [{"Plan": {}}], [{"Plan": {"Node Type": "Seq Scan"}, "Execution Time": float("nan")} ]])
def test_missing_or_invalid_measurement_is_not_zero(bad):
    with pytest.raises(ValueError, match="EXPLAIN"):
        summarize_plan(bad)


@pytest.fixture
def fake_fk_database(monkeypatch):
    """Stub only the driver boundary; no database or external calls."""
    def configure(version, revisions):
        probes = []

        class Database:
            def execute(self, statement, params=None):
                if statement.startswith("SET TRANSACTION"):
                    return None
                if statement == "SHOW server_version_num":
                    return SimpleNamespace(fetchone=lambda: (version,))
                if statement.startswith("SELECT version_num FROM "):
                    return SimpleNamespace(fetchall=lambda: [(r,) for r in revisions])
                probes.append(params)
                return SimpleNamespace(fetchone=lambda: None)

            def transaction(self):
                return nullcontext()

        monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(
            connect=lambda **params: nullcontext(Database()),
            sql=SimpleNamespace(), Error=type("DriverError", (Exception,), {}),
        ))
        return probes

    return configure


@pytest.mark.parametrize("version,revisions", [
    ("170011", ["0070"]),
    ("180001", ["0073_worker_runtime_identity"]),
    ("180001", ["0074_chat_access_and_capacity"]),
    ("180001", ["0072_merge_0071_heads"]),
    ("170011", []),
    ("170011", ["0071", "0075_document_lifecycle"]),
    ("160011", ["0075_document_lifecycle"]),
    ("190001", ["0075_document_lifecycle"]),
    ("unknown", ["0075_document_lifecycle"]),
])
def test_collect_rejects_wrong_database_identity_before_fk_probes(fake_fk_database, version, revisions):
    probes = fake_fk_database(version, revisions)
    with pytest.raises(ValueError, match="PostgreSQL 17 or 18|0075_document_lifecycle"):
        collect("postgresql+psycopg://u:p@localhost/staging_test")
    assert probes == []


@pytest.mark.parametrize("version", ["170011", "180001"])
def test_collect_accepts_supported_database_identity(fake_fk_database, version):
    probes = fake_fk_database(version, ["0075_document_lifecycle"])
    report = collect("postgresql+psycopg://u:p@localhost/staging_test")
    assert report["postgres_version_num"] == version
    assert report["schema_revisions"] == ["0075_document_lifecycle"]
    assert len(probes) == report["finding_count"] == 32
    assert report["measured_count"] == 0
    assert report["index_changes_authorized"] is False


class TaskContextDatabase:
    def __init__(self, sample=("private-owner", "private-workspace", "private-run"), rows=(1, 1, 1)):
        self.sample = sample
        self.rows = iter(rows)
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        if len(self.calls) == 1:
            return SimpleNamespace(fetchone=lambda: self.sample)
        count = next(self.rows)
        return SimpleNamespace(fetchone=lambda: ([{
            "Planning Time": 0.1, "Execution Time": 0.3,
            "Plan": {"Node Type": "Limit", "Actual Rows": count, "Actual Loops": 1,
                     "Shared Hit Blocks": 2, "Shared Read Blocks": 0,
                     "Filter": "private-owner private-workspace private-run"},
        }],))


def test_task_context_repeats_real_query_and_redacts_bindings():
    db = TaskContextDatabase()
    report = evidence.measure_task_context(db)
    assert report["status"] == "measured"
    assert report["query_id"] == "task_context_prior_tasks_v1"
    assert report["repeat_count"] == len(report["measurements"]) == 3
    assert all(row["actual_rows"] == 1 for row in report["measurements"])
    assert len(db.calls) == 4
    for statement, params in db.calls[1:]:
        assert "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)" in statement
        assert "owner_id = %s AND workspace_id = %s" in statement
        assert "agent_run_id IS NULL OR agent_run_id <> %s" in statement
        assert "state IN ('completed', 'needs_input')" in statement
        assert "ORDER BY updated_at DESC LIMIT 12" in statement
        assert params == db.sample
    assert not any(value in json.dumps(report) for value in db.sample)


def test_task_context_no_sample_is_unavailable_not_zero():
    db = TaskContextDatabase(sample=None)
    report = evidence.measure_task_context(db)
    assert report["status"] == "unavailable_no_run_context"
    assert report["repeat_count"] == 0
    assert "measurements" not in report
    assert len(db.calls) == 1


def test_task_context_measured_zero_is_valid():
    report = evidence.measure_task_context(TaskContextDatabase(rows=(0, 0, 0)))
    assert report["status"] == "measured"
    assert [row["actual_rows"] for row in report["measurements"]] == [0, 0, 0]


@pytest.mark.parametrize("rows", [(1, 2, 1), (13, 13, 13), (0.5, 0.5, 0.5)])
def test_task_context_rejects_inconsistent_or_impossible_row_counts(rows):
    with pytest.raises(ValueError, match="task context row counts"):
        evidence.measure_task_context(TaskContextDatabase(rows=rows))


@pytest.mark.parametrize("status,expected", [("measured", 0), ("unavailable_no_run_context", 2),
                                             ("unavailable_query_error", 2)])
def test_cli_requires_requested_application_probe(monkeypatch, capsys, status, expected):
    def collect_stub(url, *, application_workload=False, conversation_workload=False, project_push_workload=False):
        assert conversation_workload is False
        assert project_push_workload is False
        assert url == "synthetic-test-url"
        assert application_workload is True
        return {"finding_count": 32, "measured_count": 32,
                "task_context_workload": {"status": status}}

    monkeypatch.setenv("SHUDDHO_TEST_POSTGRES_URL", "synthetic-test-url")
    monkeypatch.setattr(evidence, "collect", collect_stub)
    monkeypatch.setattr(sys, "argv", ["day8_fk_plan_evidence", "--disposable-confirmed",
                                      "--application-workload"])
    assert evidence.main() == expected
    assert json.loads(capsys.readouterr().out)["task_context_workload"]["status"] == status


class ConversationPlanDatabase:
    def __init__(self, sample=("private-owner", "private-conversation", 25),
                 rows=(25, 25, 25, 10, 10, 10, 0, 0, 0, 13, 13, 13)):
        self.sample = sample
        self.rows = iter(rows)
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        if len(self.calls) == 1:
            return SimpleNamespace(fetchone=lambda: self.sample)
        return SimpleNamespace(fetchone=lambda: ([{
            "Planning Time": 0.1, "Execution Time": 0.3,
            "Plan": {"Node Type": "Limit", "Actual Rows": next(self.rows), "Actual Loops": 1,
                     "Shared Hit Blocks": 2, "Shared Read Blocks": 0,
                     "Filter": "private-owner private-conversation"},
        }],))


def test_conversation_workload_real_query_shapes_and_redaction():
    db = ConversationPlanDatabase()
    report = evidence.measure_conversation_workload(db)
    assert report["status"] == "measured"
    assert report["query_id"] == "conversation_message_reads_v1"
    assert report["repeat_count"] == 12
    assert "deleted IS FALSE" in db.calls[0][0]
    assert "message_sequence > 0" in db.calls[0][0]
    assert len(db.calls) == 13
    cases = report["cases"]
    assert list(cases) == ["first_page", "late_page", "exhausted_page", "reply_history"]
    for i, (case, count, tail) in enumerate(zip(cases, (25, 10, 0, 13), ((0, 100), (15, 20), (25, 100), (25,)))):
        assert cases[case]["repeat_count"] == 3
        assert [m["actual_rows"] for m in cases[case]["measurements"]] == [count] * 3
        for statement, params in db.calls[1 + 3*i:4 + 3*i]:
            assert "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)" in statement
            assert "owner_id = %s AND conversation_id = %s" in statement
            assert params == (*db.sample[:2], *tail)
            if case == "reply_history":
                assert "sequence <= %s ORDER BY sequence DESC LIMIT 13" in statement
            else:
                assert "sequence > %s ORDER BY sequence ASC LIMIT %s" in statement
    assert not any(value in json.dumps(report) for value in db.sample[:2])


def test_conversation_workload_absent_sample_is_unavailable():
    db = ConversationPlanDatabase(sample=None)
    report = evidence.measure_conversation_workload(db)
    assert report["status"] == "unavailable_no_conversation_context"
    assert report["repeat_count"] == 0
    assert "cases" not in report
    assert len(db.calls) == 1


@pytest.mark.parametrize("rows", [
    (25, 24, 25), (101, 101, 101), (0.5, 0.5, 0.5),
    (25, 25, 25, 10, 10, 10, 1, 1, 1),
    (25, 25, 25, 10, 10, 10, 0, 0, 0, 14, 14, 14),
])
def test_conversation_workload_rejects_invalid_counts(rows):
    with pytest.raises(ValueError, match="conversation workload row counts"):
        evidence.measure_conversation_workload(ConversationPlanDatabase(rows=rows))


@pytest.mark.parametrize("sequence", [0, -1, True, 2.5])
def test_conversation_workload_rejects_invalid_sequence(sequence):
    with pytest.raises(ValueError, match="conversation sequence"):
        evidence.measure_conversation_workload(ConversationPlanDatabase(sample=("owner", "conversation", sequence)))


@pytest.mark.parametrize("status,expected", [("measured", 0), ("unavailable_no_conversation_context", 2),
                                             ("unavailable_query_error", 2), ("unavailable_invalid_plan", 2)])
def test_cli_requires_requested_conversation_workload(monkeypatch, capsys, status, expected):
    def collect_stub(url, *, application_workload=False, conversation_workload=False, project_push_workload=False):
        assert url == "synthetic-test-url"
        assert application_workload is False
        assert conversation_workload is True
        assert project_push_workload is False
        return {"finding_count": 32, "measured_count": 32,
                "conversation_workload": {"status": status}}

    monkeypatch.setenv("SHUDDHO_TEST_POSTGRES_URL", "synthetic-test-url")
    monkeypatch.setattr(evidence, "collect", collect_stub)
    monkeypatch.setattr(sys, "argv", ["day8_fk_plan_evidence", "--disposable-confirmed",
                                      "--conversation-workload"])
    assert evidence.main() == expected
    assert json.loads(capsys.readouterr().out)["conversation_workload"]["status"] == status


class ProjectPushPlanDatabase:
    def __init__(self, project_sample=("private-project", "private-owner"),
                 push_sample=("private-delivery",),
                 rows=(1, 1, 1, 2, 2, 2)):
        self.project_sample = project_sample
        self.push_sample = push_sample
        self.rows = iter(rows)
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        if statement.startswith("SELECT r.project_id, r.owner_id FROM shuddho_coworker.cw_project_resources AS r"):
            return SimpleNamespace(fetchone=lambda: self.project_sample)
        if statement.startswith("SELECT d.id FROM shuddho_coworker.cw_browser_push_deliveries"):
            return SimpleNamespace(fetchone=lambda: self.push_sample)
        return SimpleNamespace(fetchone=lambda: ([{
            "Planning Time": 0.1, "Execution Time": 0.3,
            "Plan": {"Node Type": "Limit", "Actual Rows": next(self.rows), "Actual Loops": 1,
                     "Shared Hit Blocks": 2, "Shared Read Blocks": 0,
                     "Filter": "private-owner private-project private-delivery"},
        }],))


def test_project_push_workload_measures_real_owner_scoped_and_pending_query_shapes():
    db = ProjectPushPlanDatabase()
    report = evidence.measure_project_push_workload(db)
    assert report["status"] == "measured"
    assert report["query_id"] == "project_resource_browser_push_reads_v1"
    assert report["repeat_count"] == 6
    assert report["browser_push_locking_clause_measured"] is False
    assert len(db.calls) == 8

    project_sample = db.calls[0][0]
    assert "FROM shuddho_coworker.cw_project_resources AS r" in project_sample
    assert "JOIN shuddho_coworker.cw_projects AS p ON p.id = r.project_id AND p.owner_id = r.owner_id" in project_sample
    assert "WHERE p.deleted IS FALSE" in project_sample
    assert "ORDER BY r.project_id, r.resource_type, r.resource_id LIMIT 1" in project_sample
    for statement, params in db.calls[2:5]:
        assert "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)" in statement
        assert "WHERE project_id = %s AND owner_id = %s" in statement
        assert "ORDER BY resource_type, resource_id" in statement
        assert params == db.project_sample

    push_sample = db.calls[1][0]
    assert "JOIN shuddho_coworker.cw_browser_push_subscriptions" in push_sample
    assert "JOIN shuddho_coworker.cw_notifications" in push_sample
    assert "JOIN shuddho_coworker.cw_accounts" in push_sample
    assert "d.state = %s" in push_sample
    assert "d.attempts < %s" in push_sample
    assert "(d.lease_until IS NULL OR d.lease_until < %s)" in push_sample
    assert db.calls[1][1][:2] == ("pending", 3)
    assert db.calls[1][1][2] is not None
    assert "ORDER BY d.created_at LIMIT 1" in push_sample

    for statement, params in db.calls[5:8]:
        assert "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)" in statement
        assert "d.state = %s" in statement
        assert "d.attempts < %s" in statement
        assert "(d.lease_until IS NULL OR d.lease_until < %s)" in statement
        assert "ORDER BY d.created_at LIMIT %s" in statement
        assert "FOR UPDATE" not in statement
        assert params[:2] == ("pending", 3)
        assert params[2] == db.calls[1][1][2]
        assert params[3] == 20

    cases = report["cases"]
    assert list(cases) == ["project_resource_links", "browser_push_pending_candidates"]
    assert cases["project_resource_links"]["repeat_count"] == 3
    assert [m["actual_rows"] for m in cases["project_resource_links"]["measurements"]] == [1, 1, 1]
    assert cases["browser_push_pending_candidates"]["repeat_count"] == 3
    assert [m["actual_rows"] for m in cases["browser_push_pending_candidates"]["measurements"]] == [2, 2, 2]
    encoded = json.dumps(report)
    assert not any(value in encoded for value in ("private-project", "private-owner", "private-delivery"))


@pytest.mark.parametrize("project_sample,push_sample,expected,calls", [
    (None, ("private-delivery",), "unavailable_no_project_resource_context", 1),
    (("private-project", "private-owner"), None, "unavailable_no_pending_delivery_context", 2),
])
def test_project_push_workload_missing_context_is_unavailable(project_sample, push_sample, expected, calls):
    db = ProjectPushPlanDatabase(project_sample=project_sample, push_sample=push_sample)
    report = evidence.measure_project_push_workload(db)
    assert report["status"] == expected
    assert report["repeat_count"] == 0
    assert "cases" not in report
    assert len(db.calls) == calls


@pytest.mark.parametrize("rows,match", [
    ((1, 0, 1, 2, 2, 2), "project resource row counts"),
    ((1001, 1001, 1001, 2, 2, 2), "project resource row counts"),
    ((1, 1, 1, 21, 21, 21), "browser push row counts"),
    ((1, 1, 1, 2, 2.5, 2), "browser push row counts"),
])
def test_project_push_workload_rejects_invalid_row_counts(rows, match):
    with pytest.raises(ValueError, match=match):
        evidence.measure_project_push_workload(ProjectPushPlanDatabase(rows=rows))


@pytest.mark.parametrize("status,expected", [
    ("measured", 0), ("unavailable_no_project_resource_context", 2),
    ("unavailable_no_pending_delivery_context", 2), ("unavailable_query_error", 2),
    ("unavailable_invalid_plan", 2),
])
def test_cli_requires_requested_project_push_workload(monkeypatch, capsys, status, expected):
    def collect_stub(url, *, application_workload=False, conversation_workload=False, project_push_workload=False):
        assert url == "synthetic-test-url"
        assert application_workload is False
        assert conversation_workload is False
        assert project_push_workload is True
        return {"finding_count": 32, "measured_count": 32,
                "project_push_workload": {"status": status}}

    monkeypatch.setenv("SHUDDHO_TEST_POSTGRES_URL", "synthetic-test-url")
    monkeypatch.setattr(evidence, "collect", collect_stub)
    monkeypatch.setattr(sys, "argv", ["day8_fk_plan_evidence", "--disposable-confirmed",
                                      "--project-push-workload"])
    assert evidence.main() == expected
    assert json.loads(capsys.readouterr().out)["project_push_workload"]["status"] == status


class FanoutPlanDatabase:
    def __init__(self, sample_rows, plan_rows):
        self.sample_rows = sample_rows
        self.plan_rows = iter(plan_rows)
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        if len(self.calls) == 1:
            return SimpleNamespace(fetchall=lambda: self.sample_rows)
        actual_rows = next(self.plan_rows)
        return SimpleNamespace(fetchone=lambda: ([{
            "Planning Time": 0.1, "Execution Time": 0.3,
            "Plan": {"Node Type": "Index Scan", "Actual Rows": actual_rows, "Actual Loops": 1,
                     "Shared Hit Blocks": 2, "Shared Read Blocks": 0,
                     "Filter": "private-sample-key"},
        }],))


def test_fk_fanout_measures_low_median_high_with_bound_scalar_keys_and_redaction():
    psycopg = pytest.importorskip("psycopg")
    keys = ("private-low-key", "private-median-key", "private-high-key")
    samples = [
        (keys[0], 1, 3, 6, "low"),
        (keys[1], 2, 3, 6, "median"),
        (keys[2], 3, 3, 6, "high"),
    ]
    db = FanoutPlanDatabase(samples, [1, 1, 1, 2, 2, 2, 3, 3, 3])
    report = evidence.measure_fk_fanout_workload(db, psycopg.sql, "cw_tasks", ["workspace_id"])
    assert report["status"] == "measured"
    assert report["query_id"] == "fk_child_key_fanout_v1"
    assert report["sample_strategy"] == "low_median_high_child_fanout"
    assert report["distinct_key_count"] == 3
    assert report["nonnull_child_rows"] == 6
    assert report["repeat_count"] == 9
    assert list(report["samples"]) == ["low", "median", "high"]
    assert [report["samples"][name]["child_rows"] for name in ("low", "median", "high")] == [1, 2, 3]
    assert all(report["samples"][name]["repeat_count"] == 3 for name in report["samples"])
    assert len(db.calls) == 10
    assert [params for _, params in db.calls[1:4]] == [(keys[0],)] * 3
    assert [params for _, params in db.calls[4:7]] == [(keys[1],)] * 3
    assert [params for _, params in db.calls[7:10]] == [(keys[2],)] * 3
    encoded = json.dumps(report)
    assert not any(key in encoded for key in keys)


def test_fk_fanout_preserves_composite_key_order_and_redacts_both_columns():
    psycopg = pytest.importorskip("psycopg")
    keys = (
        ("private-owner-low", "private-workspace-low"),
        ("private-owner-median", "private-workspace-median"),
        ("private-owner-high", "private-workspace-high"),
    )
    samples = [
        (*keys[0], 1, 3, 6, "low"),
        (*keys[1], 2, 3, 6, "median"),
        (*keys[2], 3, 3, 6, "high"),
    ]
    db = FanoutPlanDatabase(samples, [1, 1, 1, 2, 2, 2, 3, 3, 3])
    report = evidence.measure_fk_fanout_workload(
        db, psycopg.sql, "cw_project_resources", ["project_id", "owner_id"]
    )
    assert report["status"] == "measured"
    assert [params for _, params in db.calls[1:4]] == [keys[0]] * 3
    assert [params for _, params in db.calls[4:7]] == [keys[1]] * 3
    assert [params for _, params in db.calls[7:10]] == [keys[2]] * 3
    encoded = json.dumps(report)
    assert not any(value in encoded for key in keys for value in key)


@pytest.mark.parametrize("samples,expected", [
    ([], "unavailable_no_nonnull_child_keys"),
    ([("private-one", 1, 2, 3, "low"), ("private-two", 2, 2, 3, "high")],
     "unavailable_insufficient_distinct_keys"),
])
def test_fk_fanout_missing_or_insufficient_keys_are_unavailable(samples, expected):
    psycopg = pytest.importorskip("psycopg")
    db = FanoutPlanDatabase(samples, [])
    report = evidence.measure_fk_fanout_workload(db, psycopg.sql, "cw_tasks", ["workspace_id"])
    assert report["status"] == expected
    assert report["repeat_count"] == 0
    assert "samples" not in report
    assert len(db.calls) == 1


def test_fk_fanout_rejects_plan_row_counts_that_disagree_with_grouped_fanout():
    psycopg = pytest.importorskip("psycopg")
    samples = [
        ("private-low", 1, 3, 6, "low"),
        ("private-median", 2, 3, 6, "median"),
        ("private-high", 3, 3, 6, "high"),
    ]
    db = FanoutPlanDatabase(samples, [1, 1, 1, 2, 2, 2, 3, 3, 4])
    with pytest.raises(ValueError, match="fan-out plan row count"):
        evidence.measure_fk_fanout_workload(db, psycopg.sql, "cw_tasks", ["workspace_id"])


@pytest.mark.parametrize("status,expected", [("measured", 0), ("incomplete", 2)])
def test_cli_requires_complete_requested_fk_fanout_workload(monkeypatch, capsys, status, expected):
    def collect_stub(url, *, application_workload=False, conversation_workload=False,
                     project_push_workload=False, fanout_workload=False):
        assert url == "synthetic-test-url"
        assert application_workload is False
        assert conversation_workload is False
        assert project_push_workload is False
        assert fanout_workload is True
        return {
            "finding_count": 32, "measured_count": 32,
            "fk_fanout_workload": {"status": status},
        }

    monkeypatch.setenv("SHUDDHO_TEST_POSTGRES_URL", "synthetic-test-url")
    monkeypatch.setattr(evidence, "collect", collect_stub)
    monkeypatch.setattr(sys, "argv", [
        "day8_fk_plan_evidence", "--disposable-confirmed", "--fanout-workload",
    ])
    assert evidence.main() == expected
    assert json.loads(capsys.readouterr().out)["fk_fanout_workload"]["status"] == status


def test_fk_fanout_allows_tied_cardinalities_when_keys_are_distinct():
    psycopg = pytest.importorskip("psycopg")
    samples = [
        ("private-a", 2, 3, 6, "low"),
        ("private-b", 2, 3, 6, "median"),
        ("private-c", 2, 3, 6, "high"),
    ]
    db = FanoutPlanDatabase(samples, [2] * 9)
    report = evidence.measure_fk_fanout_workload(db, psycopg.sql, "cw_tasks", ["workspace_id"])
    assert report["status"] == "measured"
    assert [report["samples"][name]["child_rows"] for name in ("low", "median", "high")] == [2, 2, 2]
    assert [params for _, params in db.calls[1:4]] == [("private-a",)] * 3
    assert [params for _, params in db.calls[4:7]] == [("private-b",)] * 3
    assert [params for _, params in db.calls[7:10]] == [("private-c",)] * 3


def test_fk_fanout_rejects_duplicate_keys_across_bucket_labels():
    psycopg = pytest.importorskip("psycopg")
    samples = [
        ("private-duplicate", 1, 3, 3, "low"),
        ("private-duplicate", 1, 3, 3, "median"),
        ("private-duplicate", 1, 3, 3, "high"),
    ]
    db = FanoutPlanDatabase(samples, [1] * 9)
    with pytest.raises(ValueError, match="distinct child keys"):
        evidence.measure_fk_fanout_workload(db, psycopg.sql, "cw_tasks", ["workspace_id"])
