"""Rank paper-label measurements by univariate Fisher separation."""
from collections import Counter
from math import fsum
from statistics import mean

from scipy.stats import rankdata


FIELDS = {
    "label_contrast": ("contrast_card", 2, "check_ink_to_paper_contrast", "percent"),
    "label_blank_mm": ("marking_ruler", 1, "measure_remaining_writable_strip", "mm"),
    "closure_overlap_mm": ("seal_template", 2, "measure_closed_paper_overlap", "mm"),
    "marker_smear_mm": ("marking_ruler", 1, "measure_ink_smear_width", "mm"),
    "paper_gsm": ("paper_scale", 3, "measure_paper_mass_per_area", "g_per_square_m"),
    "bag_width_mm": ("marking_ruler", 1, "measure_closed_bag_width", "mm"),
}
LABELS = ("release", "rewrite")


def statistics(rows, field):
    group = {label: [row[field] for row in rows if row["verdict"] == label] for label in LABELS}
    centers = [mean(group[label]) for label in LABELS]
    total_center = mean(row[field] for row in rows)
    among = fsum(len(group[label]) * (center - total_center) ** 2 for label, center in zip(LABELS, centers))
    within = fsum((value - center) ** 2 for label, center in zip(LABELS, centers) for value in group[label])
    if within > 1e-12:
        score = among / within
        perfect = False
    else:
        # No within-class variation must be treated separately from a constant field.
        score = None if among > 1e-12 else 0.0
        perfect = score is None
    return score, perfect, mean(centers), centers[0] >= centers[1]


def _auc(rows, field, high):
    positive = [row["verdict"] == "release" for row in rows]
    ranks = rankdata([row[field] if high else -row[field] for row in rows])
    hits = sum(positive)
    return (fsum(rank for rank, pos in zip(ranks, positive) if pos) - hits * (hits + 1) / 2) / (hits * (len(rows) - hits))


def balanced_accuracy(rows, field, cutoff, high):
    rights = Counter()
    denominator = Counter(row["verdict"] for row in rows)
    for row in rows:
        released = row[field] >= cutoff if high else row[field] <= cutoff
        rights[row["verdict"]] += released == (row["verdict"] == "release")
    return mean(rights[label] / denominator[label] for label in LABELS)


def split_desks(rows):
    """The original, deterministic train/holdout desk split (every fourth desk)."""
    desks = sorted({row["desk"] for row in rows})
    if len(desks) < 4:
        raise ValueError("Include at least four desks.")
    held_out = set(desks[::4])
    return (sorted(set(desks) - held_out), sorted(held_out))


def evaluate(rows, params):
    desks = sorted({row["desk"] for row in rows})
    if len(desks) < 4 or {row["verdict"] for row in rows} != set(LABELS):
        raise ValueError("Include at least four desks with release and rewrite verdicts.")
    held_out_desks = set(desks[::4])
    train = [row for row in rows if row["desk"] not in held_out_desks]
    held_out = [row for row in rows if row["desk"] in held_out_desks]
    if any(sum(row["verdict"] == label for row in part) < 4 for part in (train, held_out) for label in LABELS):
        raise ValueError("Both train and holdout desks must contain four examples of each verdict.")
    scored = [(field, *statistics(train, field)) for field in FIELDS]
    scored.sort(key=lambda entry: (not entry[2], -(entry[1] or 0.0), entry[0]))
    output = []
    for index, (field, score, perfect, cutoff, high) in enumerate(scored, 1):
        station, units, task, measure_unit = FIELDS[field]
        holdout_accuracy = balanced_accuracy(held_out, field, cutoff, high)
        auc = _auc(held_out, field, high)
        output.append({
            "id": field, "rank": index, "fisher_score": round(score, 8) if score is not None else None,
            "perfect_fit_separation": perfect, "recommended": index <= params.recommended_fields and (perfect or score > 0.1),
            "measurement_tool": station, "tool_units": units, "measure_unit": measure_unit, "task": task,
            "nominal_cutoff": round(cutoff, 6), "pass_if": "at_least" if high else "at_most",
            "validation_balanced_accuracy": round(holdout_accuracy, 6), "validation_auc": round(float(auc), 6),
            "review": bool(index <= params.recommended_fields and holdout_accuracy < 0.7),
        })
    return {
        "metrics": {"holdout_balanced_accuracy": output[0]["validation_balanced_accuracy"],
                    "leading_holdout_auc": output[0]["validation_auc"]},
        "diagnostics": {"training_rows": len(train), "holdout_rows": len(held_out), "holdout_desks": sorted(held_out_desks),
                        "leading_feature": output[0]["id"], "target": "historical_packaging_verdict",
                        "recommended_fields": params.recommended_fields},
        "records": output,
    }
