"""Late corrections, whole-card releases and remaining-capacity replanning.

The original training/holdout split is fixed when a run is computed: a
correction that arrives afterwards never re-splits the desks. Every nominal
boundary is recomputed from the *original* training desks using the corrected
verdicts.

A paper label is released only when it passes the whole card set (the
conjunction of every card in the set). That set must reach the original handoff
threshold on balanced accuracy at *each* original holdout desk, not merely in
aggregate.

Tool time already checked out is never refunded. A tool that was prepared once
is not prepared again, and readings are reused per measurement item, so an
already-measured field costs no extra block.

Entry points
------------
``amend`` / ``recalibrate`` / ``conjunction_validation`` / ``choose_cards`` are
the primitives. ``replay`` folds a confirmation-ordered event timeline into the
state machine used by the HTTP layer; it takes plain dictionaries so it can be
exercised without a database.
"""
from collections import Counter
from itertools import combinations
from math import fsum
from statistics import mean

from src.domain import algorithm
from src.domain.decision import RULE


CAPACITY_UNIT = "one_packaging_tool_setup_block"
RULE_NAME = "all_cards_must_pass"


# --------------------------------------------------------------------------- #
# Corrections and recalibration
# --------------------------------------------------------------------------- #
def amend(rows, corrections):
    """Apply ordered corrections; the latest confirmed verdict wins per label."""
    known = {row["id"] for row in rows}
    latest = {}
    for change in corrections:
        if change["observation_id"] not in known:
            raise ValueError(f"Correction refers to an unknown observation: {change['observation_id']}.")
        if change["verdict"] not in algorithm.LABELS:
            raise ValueError(f"Correction verdict must be one of {', '.join(algorithm.LABELS)}.")
        # Corrections arrive in confirmation order, so later writes win.
        latest[change["observation_id"]] = change["verdict"]
    amended = []
    for row in rows:
        row = dict(row)
        if row["id"] in latest:
            row["verdict"] = latest[row["id"]]
        amended.append(row)
    return amended


def split(rows, holdout_desks):
    held_out = set(holdout_desks)
    return [row for row in rows if row["desk"] not in held_out], [row for row in rows if row["desk"] in held_out]


def recalibrate(rows, holdout_desks, recommended_fields):
    """Recompute every field's boundary on the original training desks."""
    train, holdout = split(rows, holdout_desks)
    if not train:
        raise ValueError("The original training desks contain no observations.")
    for label in algorithm.LABELS:
        if not any(row["verdict"] == label for row in train):
            raise ValueError(f"The corrected training desks contain no {label} verdicts.")
    holdout_has_both = all(any(row["verdict"] == label for row in holdout) for label in algorithm.LABELS)
    scored = []
    for field in algorithm.FIELDS:
        station, units, task, measure_unit = algorithm.FIELDS[field]
        score, perfect, cutoff, high = algorithm.statistics(train, field)
        accuracy = algorithm.balanced_accuracy(holdout, field, cutoff, high) if holdout_has_both else None
        scored.append({
            "id": field, "fisher_score": round(score, 8) if score is not None else None,
            "perfect_fit_separation": perfect, "measurement_tool": station,
            "tool_units": units, "measure_unit": measure_unit, "task": task,
            "nominal_cutoff": round(cutoff, 6), "pass_if": "at_least" if high else "at_most",
            "validation_balanced_accuracy": round(accuracy, 6) if accuracy is not None else None,
        })
    scored.sort(key=lambda row: (row["fisher_score"] is None, -(row["fisher_score"] or 0.0), row["id"]))
    for index, row in enumerate(scored, 1):
        row["rank"] = index
        row["recommended"] = index <= recommended_fields and (
            row["perfect_fit_separation"] or (row["fisher_score"] or 0.0) > 0.1)
        row["review"] = index <= recommended_fields and (
            row["validation_balanced_accuracy"] is None or row["validation_balanced_accuracy"] < 0.7)
    return {"training_rows": len(train), "holdout_rows": len(holdout),
            "holdout_desks": sorted(set(holdout_desks)), "records": scored}


def eligible_fields(records):
    """Fields that passed the holdout screen and may be issued as cards."""
    return [row["id"] for row in records if row["recommended"] and not row["review"]]


# --------------------------------------------------------------------------- #
# Whole-set release gate
# --------------------------------------------------------------------------- #
def passes(row, card):
    value = row[card["id"]]
    return value >= card["nominal_cutoff"] if card["pass_if"] == "at_least" else value <= card["nominal_cutoff"]


def passes_set(row, cards):
    return bool(cards) and all(passes(row, card) for card in cards)


def _desk_accuracy(rows, cards):
    denominator = Counter(row["verdict"] for row in rows)
    if denominator["release"] == 0 or denominator["rewrite"] == 0:
        return None
    rights = Counter()
    for row in rows:
        predicted = "release" if all(passes(row, card) for card in cards) else "rewrite"
        rights[row["verdict"]] += predicted == row["verdict"]
    return mean(rights[label] / denominator[label] for label in algorithm.LABELS)


def conjunction_validation(rows, cards, holdout_desks):
    """Balanced accuracy of the whole card set on every original holdout desk."""
    per_desk = {}
    for desk in sorted(set(holdout_desks)):
        per_desk[desk] = _desk_accuracy([row for row in rows if row["desk"] == desk], cards)
    complete = bool(per_desk) and all(value is not None for value in per_desk.values())
    minimum = min(per_desk.values()) if complete else None
    return {"cards": [card["id"] for card in cards], "per_holdout_desk": per_desk,
            "min_balanced_accuracy": round(minimum, 6) if minimum is not None else None,
            "threshold": RULE["threshold"], "eligible": bool(complete and minimum >= RULE["threshold"]),
            "rule": RULE_NAME}


def released_labels(rows, cards, already_released):
    """Labels not yet released that pass the whole card set now."""
    released = set(already_released)
    return [row["id"] for row in rows if row["id"] not in released and all(passes(row, card) for card in cards)]


def boundary_view(records, fields):
    """Stable, read-back representation of the released boundaries."""
    by_id = {row["id"]: row for row in records}
    return {
        "cards": [
            {"id": field, "nominal_cutoff": by_id[field]["nominal_cutoff"],
             "direction": by_id[field]["pass_if"], "measure_unit": by_id[field]["measure_unit"],
             "measurement_tool": by_id[field]["measurement_tool"], "rank": by_id[field]["rank"]}
            for field in fields if field in by_id
        ],
        "rule": RULE_NAME,
        "threshold": RULE["threshold"],
    }


# --------------------------------------------------------------------------- #
# Tool-capacity accounting
# --------------------------------------------------------------------------- #
def tool_setup(cards):
    """Setup blocks per tool for a card list (a shared tool is prepared once)."""
    setup = {}
    for card in cards:
        tool = card["measurement_tool"]
        setup[tool] = max(setup.get(tool, 0), card["tool_units"])
    return setup


def blocks(tools):
    return sum(tools.values())


def merge_setup(*setups):
    merged = {}
    for setup in setups:
        for tool, units in (setup or {}).items():
            merged[tool] = max(merged.get(tool, 0), units)
    return merged


def choose_cards(records, holdout_rows, holdout_desks, capacity, spent_tools=None):
    """Pick the most valuable whole card set that fits the remaining blocks.

    ``spent_tools`` is the cumulative setup already checked out and is never
    refunded. A tool that is already prepared is not prepared again, so a card
    built on a measured item costs no extra block; readings are reused per
    measurement item. Every candidate is drawn from the fields that still pass
    the holdout screen. Returns ``None`` when no combination reaches the
    threshold on every original holdout desk.
    """
    by_id = {row["id"]: row for row in records}
    spent = dict(spent_tools or {})
    candidates = [by_id[field] for field in eligible_fields(records)]
    remaining = capacity - blocks(spent)
    best = None
    for size in range(len(candidates) + 1):
        for chosen in combinations(candidates, size):
            if not chosen:
                continue
            setup = merge_setup(spent, tool_setup(chosen))
            cost = blocks(setup) - blocks(spent)
            if cost < 0 or cost > remaining:
                continue
            validation = conjunction_validation(holdout_rows, chosen, holdout_desks)
            if not validation["eligible"]:
                continue
            value = fsum(card["validation_balanced_accuracy"] - 0.5 for card in chosen)
            key = (round(value, 9), -cost, len(chosen), tuple(-card["rank"] for card in chosen))
            if best is None or key > best[0]:
                best = (key, chosen, setup, cost, validation)
    if best is None:
        return None
    _, chosen, setup, cost, validation = best
    return {
        "cards": [card["id"] for card in chosen],
        "tool_setup": setup,
        "spent_blocks": blocks(setup),
        "additional_blocks": cost,
        "remaining_blocks": remaining,
        "capacity": capacity,
        "validation": validation,
    }


# --------------------------------------------------------------------------- #
# Event replay
# --------------------------------------------------------------------------- #
def _event_state(rows, holdout_desks, recommended_fields, corrections):
    amended = amend(rows, corrections)
    recalibrated = recalibrate(amended, holdout_desks, recommended_fields)
    return amended, recalibrated, {row["id"]: row for row in recalibrated["records"]}


def replay(rows, holdout_desks, recommended_fields, events):
    """Replay label events, in confirmation order, into the current state.

    Event payloads: ``correction`` ``{"observation_id","verdict"}``; ``checkout``
    ``{"cards","tool_setup","capacity"}``; ``release`` ``{"observation_id"}``;
    ``approval`` ``{"cards","tool_setup"}``; ``handoff`` ``{}``.

    The timeline is replayed rather than overwritten, so concurrent corrections,
    checkouts and releases resolve strictly by confirmation time:

    * a correction only changes training verdicts for boundaries computed *after*
      it, so boundaries are cached whenever they could matter;
    * a release is honoured only if, at its own point in the timeline, the then
      active card set still qualifies and the label passes the whole set; its
      original verdict is stored and kept even if a later correction arrives;
    * an approval activates a replacement set only after revalidation at that
      point; an already-issued card reuses its readings and its tool blocks are
      never refunded.

    After the timeline, if the active set no longer qualifies, the old boundary
    is retired: labels not yet released stop using it, and the state becomes
    ``pending_approval`` when an affordable qualifying set exists in the
    remaining blocks, otherwise ``manual``.
    """
    by_observation = {row["id"]: row for row in rows}
    corrections = []
    active = None
    released = {}
    handed_off = False

    def state():
        try:
            return _event_state(rows, holdout_desks, recommended_fields, corrections)
        except ValueError:
            # A correction set that wipes out a verdict class cannot recalibrate;
            # the boundary becomes unusable rather than crashing the replay.
            return None

    for event in events:
        kind, payload = event["kind"], event["payload"]
        if kind == "correction":
            corrections.append({"observation_id": payload["observation_id"], "verdict": payload["verdict"]})
        elif kind == "checkout":
            active = {"cards": list(payload["cards"]), "capacity": payload["capacity"],
                      "tool_setup": dict(payload.get("tool_setup") or {})}
            handed_off = False
        elif kind == "approval":
            if active is not None and state() is not None:
                amended, _, records = state()
                cards = [records[field] for field in payload["cards"] if field in records]
                if cards and conjunction_validation(amended, cards, holdout_desks)["eligible"]:
                    active["cards"] = list(payload["cards"])
                    active["tool_setup"] = merge_setup(active.get("tool_setup"), payload.get("tool_setup") or {})
                    handed_off = False
        elif kind == "release":
            observation_id = payload["observation_id"]
            observation = by_observation.get(observation_id)
            if active is None or observation is None or observation_id in released or state() is None:
                continue
            amended, recalibrated, records = state()
            cards = [records[field] for field in active["cards"] if field in records]
            if not cards:
                continue
            if not conjunction_validation(amended, cards, holdout_desks)["eligible"]:
                continue
            if all(passes(observation, card) for card in cards):
                verdict = next(row["verdict"] for row in amended if row["id"] == observation_id)
                released[observation_id] = {
                    "verdict": verdict,
                    "boundary": boundary_view(recalibrated["records"], active["cards"]),
                }
        elif kind == "handoff":
            handed_off = True
        else:
            raise ValueError(f"Unknown label event: {kind}.")

    final = state()
    if final is None:
        # No correction state can be recalibrated: the boundary is unusable.
        retained = [{"observation_id": key, "verdict": value["verdict"], "boundary": value["boundary"]}
                    for key, value in released.items()]
        return {"status": "manual", "manual": True, "boundaries": None, "cards": [],
                "validation": None, "active": False, "releases": [],
                "retained": retained, "held": [row["id"] for row in rows if row["id"] not in released],
                "proposal": None, "capacity": None, "recalibrated": None, "corrections": len(corrections)}
    amended, recalibrated, records_by_id = final
    retained = [{"observation_id": key, "verdict": value["verdict"], "boundary": value["boundary"]}
                for key, value in released.items()]
    retained_ids = set(released)
    boundaries = boundary_view(recalibrated["records"], active["cards"]) if active is not None else None
    base = {"recalibrated": recalibrated, "corrections": len(corrections), "boundaries": boundaries}

    def held(labels_set):
        return [row["id"] for row in rows if row["id"] not in retained_ids and row["id"] not in labels_set]

    if active is None:
        return {**base, "status": "not_checked_out", "boundaries": None, "manual": False,
                "cards": [], "validation": None, "active": False, "releases": [],
                "retained": retained, "held": held(set()), "proposal": None, "capacity": None}

    cards = [records_by_id[field] for field in active["cards"] if field in records_by_id]
    validation = conjunction_validation(amended, cards, holdout_desks)
    capacity = active["capacity"]
    spent = dict(active.get("tool_setup") or tool_setup(cards))
    capacity_view = {"capacity": capacity, "tool_setup": spent, "spent_blocks": blocks(spent),
                     "remaining_blocks": max(capacity - blocks(spent), 0), "unit": CAPACITY_UNIT}

    if validation["eligible"]:
        amended_by_id = {row["id"]: row for row in amended}
        newly = released_labels(amended, cards, retained_ids)
        new_releases = [{"observation_id": label, "verdict": amended_by_id[label]["verdict"]} for label in newly]
        return {**base, "status": "active",
                "boundaries": boundary_view(recalibrated["records"], active["cards"]),
                "manual": False, "cards": active["cards"], "validation": validation, "active": True,
                "releases": new_releases, "retained": retained,
                "held": held(set(newly)), "proposal": None, "capacity": capacity_view}

    if handed_off:
        return {**base, "status": "manual", "boundaries": None, "manual": True,
                "cards": [], "validation": validation, "active": False, "releases": [],
                "retained": retained, "held": held(set()), "proposal": None, "capacity": capacity_view}

    augmentation = choose_cards(recalibrated["records"], amended, holdout_desks, capacity, spent_tools=spent)
    if augmentation is None:
        return {**base, "status": "manual", "boundaries": None, "manual": True,
                "cards": [], "validation": validation, "active": False, "releases": [],
                "retained": retained, "held": held(set()), "proposal": None, "capacity": capacity_view}

    return {**base, "status": "pending_approval",
            "boundaries": boundary_view(recalibrated["records"], augmentation["cards"]),
            "manual": False, "cards": augmentation["cards"], "validation": validation, "active": False,
            "releases": [], "retained": retained, "held": held(set()),
            "proposal": {"cards": augmentation["cards"], "validation": augmentation["validation"],
                         "additional_blocks": augmentation["additional_blocks"],
                         "tool_setup": augmentation["tool_setup"], "requires_approval": True},
            "capacity": {"capacity": capacity, "tool_setup": augmentation["tool_setup"],
                         "spent_blocks": augmentation["spent_blocks"],
                         "remaining_blocks": max(capacity - augmentation["spent_blocks"], 0),
                         "unit": CAPACITY_UNIT}}


def corrections_from(events):
    """Extract the ordered correction list from a label event timeline."""
    return [{"observation_id": event["payload"]["observation_id"], "verdict": event["payload"]["verdict"]}
            for event in events if event["kind"] == "correction"]


def plan_checkout(rows, holdout_desks, recommended_fields, events, capacity):
    """Choose the card set for a first checkout, given the confirmed timeline."""
    amended = amend(rows, corrections_from(events))
    recalibrated = recalibrate(amended, holdout_desks, recommended_fields)
    return choose_cards(recalibrated["records"], amended, holdout_desks, capacity)
