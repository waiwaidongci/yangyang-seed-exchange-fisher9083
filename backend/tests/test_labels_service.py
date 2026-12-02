import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain import algorithm, fixture  # noqa: E402
from src.enums import RunState  # noqa: E402


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakePool:
    @contextmanager
    def connection(self):
        yield FakeConn()


class Store:
    def __init__(self, rows, run):
        self.dataset = {"id": run["dataset_id"], "rows": rows, "checksum": "x", "row_count": len(rows)}
        self.run = run
        self.events = []
        self.audit = []


def build_store():
    rows = fixture.sample_rows()
    holdout = algorithm.split_desks(rows)[1]
    from src.domain.contract import Parameters
    result = algorithm.evaluate(rows, Parameters())
    run = {
        "id": "11111111-1111-1111-1111-111111111111",
        "dataset_id": "22222222-2222-2222-2222-222222222222",
        "state": RunState.SUCCEEDED,
        "parameters": {"recommended_fields": 3},
        "report": {"diagnostics": {"holdout_desks": holdout}, "artifact": {"records": result["records"]}},
    }
    return Store(rows, run), result


def install(monkeypatch, store):
    from src.services import labels

    class Runs:
        @staticmethod
        def retrieve(conn, run_id, lock=False):
            return store.run if str(run_id) == str(store.run["id"]) else None

    class Datasets:
        @staticmethod
        def retrieve(conn, dataset_id):
            return store.dataset if str(dataset_id) == str(store.dataset["id"]) else None

    class Events:
        @staticmethod
        def append(conn, run_id, actor_id, kind, payload):
            row = {"id": len(store.events) + 1, "run_id": run_id, "kind": kind, "payload": payload}
            store.events.append(row)
            return row

        @staticmethod
        def history(conn, run_id):
            return list(store.events)

    class Audit:
        @staticmethod
        def record(conn, actor_id, action, resource, details):
            store.audit.append((action, resource, details))

    monkeypatch.setattr(labels, "runs", Runs)
    monkeypatch.setattr(labels, "datasets", Datasets)
    monkeypatch.setattr(labels, "label_events", Events)
    monkeypatch.setattr(labels, "audit", Audit)
    monkeypatch.setattr(labels, "pool", FakePool())
    return labels


def test_service_checkout_release_and_state(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CheckoutInput, ReleaseInput

    run_id = store.run["id"]
    checked = labels.checkout(run_id, "actor", CheckoutInput(capacity=5))
    state = checked["state"]
    assert state["status"] == "active"
    assert state["cards"]
    assert state["releases"]

    ids = [item["observation_id"] for item in state["releases"][:3]]
    released = labels.release(run_id, "actor", ReleaseInput(observation_ids=ids))
    retained_ids = {item["observation_id"] for item in released["state"]["retained"]}
    assert set(ids) <= retained_ids


def test_service_release_rejects_failing_label(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CheckoutInput, ReleaseInput
    from src.errors import Problem

    run_id = store.run["id"]
    state = labels.checkout(run_id, "actor", CheckoutInput(capacity=5))["state"]
    held = state["held"]
    assert held
    try:
        labels.release(run_id, "actor", ReleaseInput(observation_ids=[held[0]]))
    except Problem as error:
        assert error.status == 409
        assert error.code == "label_does_not_pass"
    else:
        raise AssertionError("expected rejection")


def test_service_release_before_checkout_is_rejected(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import ReleaseInput
    from src.errors import Problem

    try:
        labels.release(store.run["id"], "actor", ReleaseInput(observation_ids=["label-002"]))
    except Problem as error:
        assert error.code == "cards_not_checked_out"
    else:
        raise AssertionError("expected rejection")


def test_service_does_not_recheckout_or_refund(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CheckoutInput
    from src.errors import Problem

    run_id = store.run["id"]
    first = labels.checkout(run_id, "actor", CheckoutInput(capacity=5))["state"]
    try:
        labels.checkout(run_id, "actor", CheckoutInput(capacity=9))
    except Problem as error:
        assert error.code == "cards_already_checked_out"
    else:
        raise AssertionError("expected rejection")
    after = labels.read(run_id)["state"]
    assert after["capacity"] == first["capacity"]


def test_service_correction_then_approval_flow(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import ApprovalInput, CheckoutInput, CorrectionInput
    from src.errors import Problem

    run_id = store.run["id"]
    labels.checkout(run_id, "actor", CheckoutInput(capacity=5))
    train = [row for row in store.dataset["rows"]
             if row["desk"] not in store.run["report"]["diagnostics"]["holdout_desks"]]
    flips = [row for row in train if row["verdict"] == "release"][:18]
    for row in flips:
        state = labels.correct(run_id, "actor",
                               CorrectionInput(observation_id=row["id"], verdict="rewrite", note="late correction")).copy()["state"]
    assert state["active"] is False
    if state["status"] == "pending_approval":
        approved = labels.approve(run_id, "reviewer", ApprovalInput(note="approve replacement set"))
        assert approved["state"]["active"] is True


def test_service_handoff_requires_manual_state(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CheckoutInput, HandoffInput
    from src.errors import Problem

    run_id = store.run["id"]
    labels.checkout(run_id, "actor", CheckoutInput(capacity=5))
    try:
        labels.handoff(run_id, "reviewer", HandoffInput(reason="nothing to hand off yet"))
    except Problem as error:
        assert error.code == "handoff_not_needed"
    else:
        raise AssertionError("expected rejection")


def test_service_unknown_observation_rejected(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CorrectionInput
    from src.errors import Problem

    try:
        labels.correct(store.run["id"], "actor",
                       CorrectionInput(observation_id="nope", verdict="rewrite", note="invalid correction"))
    except Problem as error:
        assert error.code == "unknown_observation"
    else:
        raise AssertionError("expected rejection")


def test_service_handoff_succeeds_in_manual_state(monkeypatch):
    store, _ = build_store()
    labels = install(monkeypatch, store)
    from src.schemas.labels import CheckoutInput, CorrectionInput, HandoffInput

    run_id = store.run["id"]
    labels.checkout(run_id, "actor", CheckoutInput(capacity=1))
    train = [row for row in store.dataset["rows"]
             if row["desk"] not in store.run["report"]["diagnostics"]["holdout_desks"]]
    for row in [row for row in train if row["verdict"] == "release"][:60]:
        state = labels.correct(run_id, "actor",
                               CorrectionInput(observation_id=row["id"], verdict="rewrite", note="heavy late correction"))["state"]
    assert state["status"] == "manual"
    result = labels.handoff(run_id, "reviewer", HandoffInput(reason="remaining blocks cannot reach threshold"))
    assert result["state"]["status"] == "manual"
    assert result["events"][-1]["kind"] == "handoff"
