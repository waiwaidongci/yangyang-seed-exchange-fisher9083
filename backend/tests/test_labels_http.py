"""HTTP-level contract checks with a fake database, no Postgres required."""
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from src.app import app  # noqa: E402
from src.domain import algorithm, fixture  # noqa: E402
from src.domain.contract import Parameters  # noqa: E402
from src.enums import Role, RunState  # noqa: E402
from src.security import current_user  # noqa: E402


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, *args, **kwargs):
        raise AssertionError("unexpected SQL in HTTP test")


class FakePool:
    @contextmanager
    def connection(self):
        yield FakeConn()


def make_state():
    rows = fixture.sample_rows()
    holdout = algorithm.split_desks(rows)[1]
    result = algorithm.evaluate(rows, Parameters())
    run_id = "11111111-1111-1111-1111-111111111111"
    dataset_id = "22222222-2222-2222-2222-222222222222"
    return {
        "rows": rows, "holdout": holdout,
        "run": {"id": run_id, "dataset_id": dataset_id, "state": RunState.SUCCEEDED,
                "parameters": {"recommended_fields": 3},
                "report": {"diagnostics": {"holdout_desks": holdout},
                           "artifact": {"records": result["records"]}}},
        "dataset": {"id": dataset_id, "rows": rows},
        "events": [], "audit": [],
    }


@pytest.fixture
def client(monkeypatch):
    store = make_state()
    from src.services import labels

    class Runs:
        @staticmethod
        def retrieve(conn, run_id, lock=False):
            return store["run"] if str(run_id) == store["run"]["id"] else None

    class Datasets:
        @staticmethod
        def retrieve(conn, dataset_id):
            return store["dataset"] if str(dataset_id) == store["dataset"]["id"] else None

    class Events:
        @staticmethod
        def append(conn, run_id, actor_id, kind, payload):
            from datetime import datetime, timezone
            row = {"id": len(store["events"]) + 1, "run_id": run_id, "kind": kind, "payload": payload,
                   "confirmed_at": datetime.now(timezone.utc)}
            store["events"].append(row)
            return row

        @staticmethod
        def history(conn, run_id):
            return list(store["events"])

    class Audit:
        @staticmethod
        def record(conn, actor_id, action, resource, details):
            store["audit"].append((action, resource, details))

    monkeypatch.setattr(labels, "runs", Runs)
    monkeypatch.setattr(labels, "datasets", Datasets)
    monkeypatch.setattr(labels, "label_events", Events)
    monkeypatch.setattr(labels, "audit", Audit)
    monkeypatch.setattr(labels, "pool", FakePool())

    app.dependency_overrides[current_user] = lambda: {"id": "actor", "username": "reviewer", "role": Role.REVIEWER}
    # ``TestClient`` without the context manager skips the app lifespan, so no
    # real database or Redis is opened; only the routed handler runs.
    yield TestClient(app), store
    app.dependency_overrides.clear()


def test_openapi_exposes_revision_routes():
    schema = app.openapi()
    assert "/api/runs/{run_id}/labels" in schema["paths"]
    assert "/api/runs/{run_id}/labels/checkout" in schema["paths"]
    assert "/api/runs/{run_id}/labels/releases" in schema["paths"]


def test_http_checkout_then_release(client):
    http, store = client
    run_id = store["run"]["id"]
    checked = http.post(f"/api/runs/{run_id}/labels/checkout", json={"capacity": 5})
    assert checked.status_code == 201, checked.text
    state = checked.json()
    assert state["status"] == "active"
    ids = [item["observation_id"] for item in state["releases"][:2]]
    released = http.post(f"/api/runs/{run_id}/labels/releases", json={"observation_ids": ids})
    assert released.status_code == 201, released.text
    retained = {item["observation_id"] for item in released.json()["retained"]}
    assert set(ids) <= retained


def test_http_release_rejects_failing_labels(client):
    http, store = client
    run_id = store["run"]["id"]
    state = http.post(f"/api/runs/{run_id}/labels/checkout", json={"capacity": 5}).json()
    failing = state["held"][0]
    response = http.post(f"/api/runs/{run_id}/labels/releases", json={"observation_ids": [failing]})
    assert response.status_code == 409
    assert response.json()["code"] == "label_does_not_pass"


def test_http_events_are_readable(client):
    http, store = client
    run_id = store["run"]["id"]
    http.post(f"/api/runs/{run_id}/labels/checkout", json={"capacity": 5})
    events = http.get(f"/api/runs/{run_id}/labels/events")
    assert events.status_code == 200
    assert events.json()[0]["kind"] == "checkout"


def test_http_role_gate_blocks_reader(client):
    http, store = client
    app.dependency_overrides[current_user] = lambda: {"id": "r", "username": "reader", "role": Role.READER}
    response = http.post(f"/api/runs/{store['run']['id']}/labels/checkout", json={"capacity": 5})
    assert response.status_code == 403
