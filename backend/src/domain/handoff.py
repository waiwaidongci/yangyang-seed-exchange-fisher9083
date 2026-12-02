"""Reserve setup blocks for portable measuring tools, then share the tools across fields.

The initial checklist and every revision share the same release rule: a whole
card set is only proposed when its conjunction reaches the original threshold on
balanced accuracy at each original holdout desk.
"""
from itertools import combinations
from math import fsum

from src.domain import revision


def plan(records, capacity, rows=None, holdout_desks=None):
    if rows is not None and holdout_desks:
        chosen = revision.choose_cards(records, rows, holdout_desks, capacity)
        if chosen is None:
            items = []
            selected = set()
            tools = {}
        else:
            by_id = {row["id"]: row for row in records}
            cards = [by_id[field] for field in chosen["cards"]]
            items = [{"id": row["id"], "measurement_tool": row["measurement_tool"], "instruction": row["task"],
                      "nominal_cutoff": row["nominal_cutoff"], "measure_unit": row["measure_unit"],
                      "direction": row["pass_if"]}
                     for row in cards]
            selected = {row["id"] for row in items}
            tools = chosen["tool_setup"]
        eligible = [row["id"] for row in records if row["recommended"] and not row["review"]]
        validation = revision.conjunction_validation(
            rows, [row for row in records if row["id"] in selected], holdout_desks) if selected else None
        return {"items": items, "capacity_unit": revision.CAPACITY_UNIT,
                "tool_setup_blocks": tools, "unused_blocks": capacity - sum(tools.values()),
                "manual_check_fields": [row["id"] for row in records if row["review"]],
                "deferred_fields": [field for field in eligible if field not in selected],
                "release_rule": revision.RULE_NAME,
                "min_balanced_accuracy": validation["min_balanced_accuracy"] if validation else None}

    eligible = sorted((row for row in records if row["recommended"] and not row["review"]), key=lambda row: row["rank"])
    options = []
    for size in range(min(capacity, len(eligible)) + 1):
        for cards in combinations(eligible, size):
            setup = {}
            for card in cards:
                tool = card["measurement_tool"]
                setup[tool] = max(setup.get(tool, 0), card["tool_units"])
            spent = sum(setup.values())
            if spent <= capacity:
                value = fsum(card["validation_balanced_accuracy"] - 0.5 for card in cards)
                options.append(((value, -spent, tuple(-card["rank"] for card in cards)), cards, setup))
    _, chosen, tools = max(options, key=lambda option: option[0])
    items = [{"id": row["id"], "measurement_tool": row["measurement_tool"], "instruction": row["task"],
              "nominal_cutoff": row["nominal_cutoff"], "measure_unit": row["measure_unit"], "direction": row["pass_if"]}
             for row in chosen]
    selected = {row["id"] for row in items}
    return {"items": items, "capacity_unit": revision.CAPACITY_UNIT,
            "tool_setup_blocks": tools, "unused_blocks": capacity - sum(tools.values()),
            "manual_check_fields": [row["id"] for row in records if row["review"]],
            "deferred_fields": [row["id"] for row in eligible if row["id"] not in selected]}
