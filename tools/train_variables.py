"""Fit the context classifier used by variables.py from the committed TSV."""

import csv
from math import exp
from pathlib import Path

from variables import _features, _tokens

ROOT = Path(__file__).resolve().parents[1]


def train(path: Path) -> tuple[float, ...]:
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [
            ((True, *_features(_tokens(row["left"]), _tokens(row["right"]), row["symbol"].strip())), int(row["label"]))
            for row in csv.DictReader(stream, delimiter="\t")
        ]
    weights = [0.0] * len(rows[0][0])
    for _ in range(1500):
        gradient = [0.0] * len(weights)
        for features, label in rows:
            logit = sum(weight for enabled, weight in zip(features, weights) if enabled)
            error = 1 / (1 + exp(-logit)) - label
            for index, enabled in enumerate(features):
                if enabled:
                    gradient[index] += error
        for index, derivative in enumerate(gradient):
            regularization = 0.02 * weights[index] if index else 0
            weights[index] -= 0.2 * (derivative / len(rows) + regularization)
    return tuple(round(weight, 8) for weight in weights)


if __name__ == "__main__":
    print(f"_WEIGHTS = {train(ROOT / 'examples' / 'variable-training.tsv')}")
