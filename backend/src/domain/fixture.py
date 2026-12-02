"""Simulate paper, ink and closure measurements from twelve exchange desks."""
from random import Random


def sample_rows():
    rng = Random(41138)
    rows = []
    for i in range(180):
        desk = i // 15
        accepted = i % 3 != 0
        spacing = rng.uniform(-4, 4)
        rows.append({
            "id": f"label-{i + 1:03d}", "desk": f"DESK-{desk + 1:02d}",
            "verdict": "release" if accepted else "rewrite",
            "label_contrast": round(78 + spacing + rng.gauss(0, 4) if accepted else 48 + spacing + rng.gauss(0, 6), 2),
            "label_blank_mm": round(max(0, rng.gauss(30 if accepted else 20, 6)), 2),
            "closure_overlap_mm": round(max(0, rng.gauss(15 if accepted else 11, 3)), 2),
            "marker_smear_mm": round(max(0, rng.gauss(3 if accepted else 8, 2)), 2),
            "paper_gsm": round(rng.uniform(80, 160), 2), "bag_width_mm": round(rng.uniform(65, 145), 2),
        })
    return rows
