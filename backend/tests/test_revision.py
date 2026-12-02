import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain import algorithm, fixture, revision  # noqa: E402
from src.domain.decision import RULE  # noqa: E402


def setup_module(_module):
    global ROWS, HOLDOUT, RECORDS, BY_ID
    ROWS = fixture.sample_rows()
    HOLDOUT = algorithm.split_desks(ROWS)[1]
    RECORDS = revision.recalibrate(ROWS, HOLDOUT, 3)["records"]
    BY_ID = {row["id"]: row for row in RECORDS}


def checkout_event(cards, capacity=5):
    return {"kind": "checkout", "payload": {
        "cards": cards, "tool_setup": revision.tool_setup([BY_ID[c] for c in cards]), "capacity": capacity}}


def train_release_flips(count):
    train = [row for row in ROWS if row["desk"] not in HOLDOUT]
    flips = []
    for row in train:
        if row["verdict"] == "release" and len(flips) < count:
            flips.append({"kind": "correction", "payload": {"observation_id": row["id"], "verdict": "rewrite"}})
    return flips


def test_original_split_is_stable_and_untouched_by_corrections():
    train_desks = algorithm.split_desks(ROWS)[0]
    amended = revision.amend(ROWS, [{"observation_id": ROWS[0]["id"], "verdict": "rewrite"}])
    assert algorithm.split_desks(amended)[0] == train_desks
    assert algorithm.split_desks(amended)[1] == HOLDOUT


def test_corrections_do_not_resplit_desks():
    corrections = revision.corrections_from(train_release_flips(5))
    amended = revision.amend(ROWS, corrections)
    assert algorithm.split_desks(amended)[1] == HOLDOUT
    # The boundary shifts, but the holdout desks stay the same.
    before = revision.recalibrate(ROWS, HOLDOUT, 3)["records"][0]["nominal_cutoff"]
    after = revision.recalibrate(amended, HOLDOUT, 3)["records"][0]["nominal_cutoff"]
    assert before != after


def test_whole_set_requires_every_holdout_desk_to_reach_threshold():
    cards = [BY_ID[field] for field in ("marker_smear_mm", "label_blank_mm")]
    validation = revision.conjunction_validation(ROWS, cards, HOLDOUT)
    assert validation["rule"] == "all_cards_must_pass"
    assert set(validation["per_holdout_desk"]) == set(HOLDOUT)
    assert all(value >= RULE["threshold"] for value in validation["per_holdout_desk"].values())
    assert validation["eligible"] is True


def test_weak_single_card_fails_on_some_holdout_desk():
    cards = [BY_ID["label_blank_mm"]]
    validation = revision.conjunction_validation(ROWS, cards, HOLDOUT)
    # Pooled it can be high while one desk misses the bar, which must not qualify.
    assert min(validation["per_holdout_desk"].values()) < 0.9


def test_choose_cards_respects_capacity_and_shares_tools():
    chosen = revision.choose_cards(RECORDS, ROWS, HOLDOUT, 1)
    assert chosen is not None
    assert chosen["spent_blocks"] <= 1
    # Two millimetre tasks on the same ruler cost one block.
    setup = revision.tool_setup([BY_ID[field] for field in chosen["cards"]])
    assert revision.blocks(setup) == chosen["spent_blocks"]


def test_unaffordable_capacity_yields_no_cards():
    assert revision.choose_cards(RECORDS, ROWS, HOLDOUT, 0) is None


def test_release_only_when_whole_set_passes():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert state["status"] == "active"
    releasing = state["releases"]
    passing = [item for item in releasing if revision.passes_set(
        {row["id"]: row for row in ROWS}[item["observation_id"]],
        [BY_ID[field] for field in state["cards"]])]
    assert len(passing) == len(releasing)


def test_released_labels_keep_original_verdict_after_late_correction():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    first = state["releases"][0]
    events += [{"kind": "release", "payload": {"observation_id": item["observation_id"]}}
               for item in state["releases"]]
    # Flip that released observation's verdict; the retained judgment must not move.
    events.append({"kind": "correction", "payload": {"observation_id": first["observation_id"], "verdict": "rewrite"}})
    amended = revision.replay(ROWS, HOLDOUT, 3, events)
    retained = {item["observation_id"]: item for item in amended["retained"]}
    assert retained[first["observation_id"]]["verdict"] == first["verdict"]
    assert retained[first["observation_id"]]["boundary"] is not None


def test_late_correction_retires_boundary_and_proposes_new_set():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    events += [{"kind": "release", "payload": {"observation_id": item["observation_id"]}}
               for item in revision.replay(ROWS, HOLDOUT, 3, events)["releases"]]
    events += train_release_flips(18)
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert state["active"] is False
    assert state["status"] in {"pending_approval", "manual"}
    if state["status"] == "pending_approval":
        assert state["proposal"]["requires_approval"] is True
        assert state["proposal"]["validation"]["eligible"] is True


def test_new_cards_only_enable_after_approval():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    events += train_release_flips(18)
    pending = revision.replay(ROWS, HOLDOUT, 3, events)
    assert pending["status"] == "pending_approval"
    proposal = pending["proposal"]
    approved = events + [{"kind": "approval", "payload": {"cards": proposal["cards"], "tool_setup": proposal["tool_setup"]}}]
    state = revision.replay(ROWS, HOLDOUT, 3, approved)
    assert state["status"] == "active"
    assert state["active"] is True
    assert state["cards"] == proposal["cards"]


def test_tool_blocks_are_not_refunded_on_replan():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    before = revision.replay(ROWS, HOLDOUT, 3, events)["capacity"]["spent_blocks"]
    events += train_release_flips(18)
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert state["capacity"]["spent_blocks"] >= before
    if state["status"] == "pending_approval":
        assert state["proposal"]["additional_blocks"] <= state["capacity"]["remaining_blocks"]


def test_remaining_blocks_insufficient_goes_to_manual():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"], capacity=1)]
    events += train_release_flips(60)
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert state["status"] == "manual"
    assert state["manual"] is True
    assert state["proposal"] is None


def test_replay_is_order_sensitive_for_release_then_correction():
    base = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    state = revision.replay(ROWS, HOLDOUT, 3, base)
    released_id = state["releases"][0]["observation_id"]
    original = next(row["verdict"] for row in ROWS if row["id"] == released_id)
    correction = {"kind": "correction", "payload": {"observation_id": released_id, "verdict": "rewrite"}}
    release_then_confirm = base + [{"kind": "release", "payload": {"observation_id": released_id}}, correction]
    confirm_then_release = base + [correction, {"kind": "release", "payload": {"observation_id": released_id}}]
    first = revision.replay(ROWS, HOLDOUT, 3, release_then_confirm)
    second = revision.replay(ROWS, HOLDOUT, 3, confirm_then_release)
    assert next(item for item in first["retained"] if item["observation_id"] == released_id)["verdict"] == original
    # Confirmed before the release, the correction changes the judgment the release records.
    assert next(item for item in second["retained"] if item["observation_id"] == released_id)["verdict"] == "rewrite"


def test_release_events_rejected_when_set_invalid():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    target = state["releases"][0]["observation_id"]
    events += train_release_flips(18) + [{"kind": "release", "payload": {"observation_id": target}}]
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert target not in {item["observation_id"] for item in state["retained"]}


def test_boundary_is_read_back_for_releases():
    events = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    state = revision.replay(ROWS, HOLDOUT, 3, events)
    assert state["boundaries"]["rule"] == "all_cards_must_pass"
    assert {card["id"] for card in state["boundaries"]["cards"]} == {"marker_smear_mm", "label_blank_mm"}
    events += [{"kind": "release", "payload": {"observation_id": item["observation_id"]}}
               for item in state["releases"]]
    retained = revision.replay(ROWS, HOLDOUT, 3, events)["retained"]
    assert all(item["boundary"]["rule"] == "all_cards_must_pass" for item in retained)


def test_correction_latest_confirmed_verdict_wins():
    observation = next(row for row in ROWS if row["verdict"] == "release")
    amended = revision.amend(ROWS, [
        {"observation_id": observation["id"], "verdict": "rewrite"},
        {"observation_id": observation["id"], "verdict": "release"},
    ])
    assert next(row for row in amended if row["id"] == observation["id"])["verdict"] == "release"


def test_unknown_observation_is_rejected():
    try:
        revision.amend(ROWS, [{"observation_id": "does-not-exist", "verdict": "rewrite"}])
    except ValueError as error:
        assert "unknown observation" in str(error)
    else:
        raise AssertionError("expected ValueError")


def test_approval_revalidates_at_its_point_in_time():
    base = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    # Corrupt the holdout verdicts so the checked-out set no longer qualifies.
    corrupted = [{"kind": "correction", "payload": {"observation_id": row["id"],
                                                    "verdict": "rewrite" if row["verdict"] == "release" else "release"}}
                 for row in ROWS if row["desk"] in HOLDOUT]
    stale = {"kind": "approval", "payload": {"cards": ["marker_smear_mm", "label_blank_mm"],
                                             "tool_setup": revision.tool_setup(
                                                 [BY_ID["marker_smear_mm"], BY_ID["label_blank_mm"]])}}
    state = revision.replay(ROWS, HOLDOUT, 3, base + corrupted + [stale])
    assert state["status"] == "manual"
    assert state["active"] is False


def test_correction_after_approval_keeps_the_active_set():
    base = [checkout_event(["marker_smear_mm", "label_blank_mm"])]
    approved = {"kind": "approval", "payload": {"cards": ["marker_smear_mm", "label_blank_mm"],
                                                "tool_setup": revision.tool_setup(
                                                    [BY_ID["marker_smear_mm"], BY_ID["label_blank_mm"]])}}
    later = train_release_flips(1)
    state = revision.replay(ROWS, HOLDOUT, 3, base + [approved] + later)
    assert state["active"] is True
    assert state["status"] == "active"
