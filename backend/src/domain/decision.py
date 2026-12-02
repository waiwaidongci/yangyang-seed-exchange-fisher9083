"""Handoff criterion for 社区种子交换会纸签物料验收."""


RULE = {"metric": 'holdout_balanced_accuracy', "operator": '>=', "threshold": 0.75,
        "success_action": 'release_exchange_label_inspection_cards', "fallback_action": 'sample_more_packaging_desks'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
