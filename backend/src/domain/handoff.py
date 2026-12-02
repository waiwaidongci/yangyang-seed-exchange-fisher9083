"""Reserve setup blocks for portable measuring tools, then share the tools across fields."""
from itertools import combinations
from math import fsum


def plan(records, capacity):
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
    return {"items": items, "capacity_unit": "one_packaging_tool_setup_block",
            "tool_setup_blocks": tools, "unused_blocks": capacity - sum(tools.values()),
            "manual_check_fields": [row["id"] for row in records if row["review"]],
            "deferred_fields": [row["id"] for row in eligible if row["id"] not in selected]}
