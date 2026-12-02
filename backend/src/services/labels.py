"""Corrections, card checkout, release, approval and handoff against a run.

Every mutation appends a confirmed event; the current state is recomputed by
replaying the timeline, so corrections that arrive after cards are checked out
or labels are released still resolve by confirmation order. All writes take a
row lock on the run, so the timeline is appended strictly in confirmation order.
"""
from src.database import pool
from src.domain import revision
from src.domain.contract import Parameters
from src.enums import RunState
from src.errors import Problem
from src.models import audit, datasets, label_events, runs
from src.schemas.labels import ApprovalInput, CheckoutInput, CorrectionInput, HandoffInput, ReleaseInput


def _run(conn, run_id, lock=False):
    run = runs.retrieve(conn, run_id, lock=lock)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    return run


def _ready(run):
    if run["state"] != RunState.SUCCEEDED or run["report"] is None:
        raise Problem(409, "run_not_complete", "Label revisions require a successful run.")


def _context(conn, run):
    dataset = datasets.retrieve(conn, run["dataset_id"])
    if dataset is None:
        raise Problem(404, "dataset_missing", "Observation batch was not found.")
    events = label_events.history(conn, run["id"])
    state = revision.replay(
        dataset["rows"], run["report"]["diagnostics"]["holdout_desks"],
        Parameters.model_validate(run["parameters"]).recommended_fields,
        [{"kind": row["kind"], "payload": row["payload"]} for row in events],
    )
    return dataset, events, state


def _result(run, events, state):
    return {"run_id": str(run["id"]), "events": events, "state": state}


def read(run_id):
    with pool.connection() as conn:
        run = _run(conn, run_id)
        _ready(run)
        _, events, state = _context(conn, run)
    return _result(run, events, state)


def _recompute(conn, run, actor_id, action, kind, payload, details):
    label_events.append(conn, run["id"], actor_id, kind, payload)
    audit.record(conn, actor_id, action, run["id"], details)
    _, events, state = _context(conn, run)
    return _result(run, events, state)


def correct(run_id, actor_id, data: CorrectionInput):
    with pool.connection() as conn:
        run = _run(conn, run_id, lock=True)
        _ready(run)
        dataset, _, _ = _context(conn, run)
        if data.observation_id not in {row["id"] for row in dataset["rows"]}:
            raise Problem(422, "unknown_observation", "That observation is not in the run's batch.")
        return _recompute(
            conn, run, actor_id, "label.corrected", "correction",
            {"observation_id": data.observation_id, "verdict": data.verdict, "note": data.note},
            {"observation_id": data.observation_id, "verdict": data.verdict},
        )


def checkout(run_id, actor_id, data: CheckoutInput):
    with pool.connection() as conn:
        run = _run(conn, run_id, lock=True)
        _ready(run)
        dataset, events, state = _context(conn, run)
        if state["capacity"] is not None:
            raise Problem(409, "cards_already_checked_out", "Cards are checked out once per run.")
        if state["recalibrated"] is None:
            raise Problem(409, "corrections_incomplete",
                          "The confirmed corrections leave no usable training verdicts.")
        eligible = revision.eligible_fields(state["recalibrated"]["records"])
        if data.cards is not None:
            cards = list(dict.fromkeys(data.cards))
            unknown = [field for field in cards if field not in eligible]
            if unknown:
                raise Problem(422, "card_not_eligible", f"Fields not eligible as cards: {', '.join(unknown)}.")
            records = {row["id"]: row for row in state["recalibrated"]["records"]}
            setup = revision.tool_setup([records[field] for field in cards])
            plan = {"cards": cards, "tool_setup": setup, "spent_blocks": revision.blocks(setup)}
            validation = revision.conjunction_validation(
                revision.amend(dataset["rows"], revision.corrections_from(events)),
                [records[field] for field in cards], state["recalibrated"]["holdout_desks"],
            )
            if revision.blocks(setup) > data.capacity:
                raise Problem(409, "capacity_insufficient", "The requested cards exceed the capacity.")
            if not validation["eligible"]:
                raise Problem(409, "card_set_not_qualified",
                              "The requested set misses the threshold on at least one holdout desk.")
        else:
            plan = revision.plan_checkout(
                dataset["rows"], run["report"]["diagnostics"]["holdout_desks"],
                Parameters.model_validate(run["parameters"]).recommended_fields, events, data.capacity,
            )
            if plan is None:
                raise Problem(409, "capacity_insufficient",
                              "No affordable card set reaches the threshold on every holdout desk.")
        return _recompute(
            conn, run, actor_id, "label.checked_out", "checkout",
            {"cards": plan["cards"], "tool_setup": plan["tool_setup"], "capacity": data.capacity},
            {"cards": plan["cards"], "spent_blocks": plan["spent_blocks"]},
        )


def release(run_id, actor_id, data: ReleaseInput):
    with pool.connection() as conn:
        run = _run(conn, run_id, lock=True)
        _ready(run)
        dataset, events, state = _context(conn, run)
        if state["capacity"] is None:
            raise Problem(409, "cards_not_checked_out", "Check out a card set before releasing labels.")
        if not state["active"]:
            raise Problem(409, "boundary_retired", "The boundary is retired; approve a replacement set first.")
        rows = {row["id"]: row for row in dataset["rows"]}
        unknown = [identifier for identifier in data.observation_ids if identifier not in rows]
        if unknown:
            raise Problem(422, "unknown_observation", f"Unknown observations: {', '.join(unknown[:5])}.")
        retained = {item["observation_id"] for item in state["retained"]}
        cards = {row["id"]: row for row in state["recalibrated"]["records"]}
        boundary = [cards[field] for field in state["cards"]]
        failures = sorted({
            identifier for identifier in data.observation_ids
            if identifier not in retained and not revision.passes_set(rows[identifier], boundary)
        })
        if failures:
            raise Problem(409, "label_does_not_pass",
                          f"{len(failures)} label(s) fail the whole card set: {', '.join(failures[:5])}.")
        releasing = set(data.observation_ids)
        for observation_id in data.observation_ids:
            label_events.append(conn, run["id"], actor_id, "release", {"observation_id": observation_id})
        audit.record(conn, actor_id, "label.released", run["id"],
                     {"count": len(releasing), "observation_ids": sorted(releasing)})
        _, events, state = _context(conn, run)
    return _result(run, events, state)


def approve(run_id, actor_id, data: ApprovalInput):
    with pool.connection() as conn:
        run = _run(conn, run_id, lock=True)
        _ready(run)
        _, events, state = _context(conn, run)
        proposal = state["proposal"]
        if proposal is None:
            raise Problem(409, "no_proposal", "There is no pending card set to approve.")
        return _recompute(
            conn, run, actor_id, "label.approved", "approval",
            {"cards": proposal["cards"], "tool_setup": proposal["tool_setup"], "note": data.note},
            {"cards": proposal["cards"], "additional_blocks": proposal["additional_blocks"]},
        )


def handoff(run_id, actor_id, data: HandoffInput):
    with pool.connection() as conn:
        run = _run(conn, run_id, lock=True)
        _ready(run)
        _, events, state = _context(conn, run)
        if state["status"] != "manual":
            raise Problem(409, "handoff_not_needed", "A qualifying card set is still in force.")
        return _recompute(
            conn, run, actor_id, "label.handed_off", "handoff", {"reason": data.reason},
            {"reason": data.reason},
        )
