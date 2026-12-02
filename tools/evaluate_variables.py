"""Score the frozen Russian variable benchmark. Run with python tools/evaluate_variables.py."""

import argparse
import hashlib
import json
import re
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "examples/variable-evaluation.json"
FROZEN_MANIFEST = "1346c58b972c3c32bd0e2799d1417802b2d606e5458a7df0f3729c68a8ffc590"
FROZEN_CANDIDATE = "bbf3b0ec71fa7706546821e3bbf8506c86b0b98a8633ff46c6403934726db034"
EXPLICIT = re.compile(r"(?<!\w)[A-Za-z](?!\w)")
VARIANTS = ("beta", "explicit_latin", "candidate")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def natural_inputs(rows, cache_root):
    lessons = {}
    for row in rows:
        path = cache_root / row["path"]
        if path not in lessons:
            lessons[path] = json.loads(path.read_bytes())["sentences"]
        sentence = lessons[path][row["sentence_index"]]
        text = sentence["text"]
        if (sentence["start"], sentence["end"]) != (row["start"], row["end"]) or (
            sha256(text.encode("utf-8")) != row["sha256"]
        ):
            raise ValueError(f"Cached ASR differs from frozen record {row['id']}")
        yield "natural", row, text


def score(cases, variant):
    tp = fp = fn = exact = positive = false_alarms = 0
    for row in cases:
        expected = set(row["expected"])
        predicted = set(row["predictions"][variant])
        tp += len(expected & predicted)
        fp += len(predicted - expected)
        fn += len(expected - predicted)
        exact += expected == predicted
        positive += bool(expected)
        false_alarms += not expected and bool(predicted)
    return {
        "utterances": len(cases),
        "positive": positive,
        "negative": len(cases) - positive,
        "exact": exact,
        "exact_match": exact / len(cases),
        "false_alarm_utterances": false_alarms,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
    }


def evaluate(cache_root, constructed_only, expected_candidate):
    # Normalize checkout line endings for the manifest, while preserving exact ASR text.
    raw_manifest = MANIFEST.read_bytes()
    if sha256(raw_manifest.replace(b"\r\n", b"\n")) != FROZEN_MANIFEST:
        raise ValueError("Benchmark manifest differs from the frozen version")
    manifest = json.loads(raw_manifest)
    inputs = []
    if not constructed_only:
        inputs.extend(natural_inputs(manifest["natural"], cache_root))
    inputs.extend(("constructed", row, row["text"]) for row in manifest["constructed"])

    candidate_path = ROOT / "variables.py"
    candidate_hash = sha256(candidate_path.read_bytes())
    if candidate_hash != expected_candidate:
        raise ValueError(f"Candidate SHA-256 mismatch. Found {candidate_hash}")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    recognize = runpy.run_path(str(candidate_path), run_name="variables")["recognize_variables"]
    if sha256(candidate_path.read_bytes()) != candidate_hash:
        raise ValueError("Candidate changed during loading")

    cases: list[dict] = []
    for group, row, text in inputs:
        predicted = recognize(text, from_speech=(group == "natural"))
        if not isinstance(predicted, list) or not all(isinstance(s, str) for s in predicted):
            raise TypeError(f"Candidate must return list[str] for {row['id']}")
        cases.append({
            "id": row["id"],
            "group": group,
            "tags": row["tags"],
            "expected": row["expected"],
            "predictions": {
                "beta": [],
                "explicit_latin": sorted(set(EXPLICIT.findall(text))),
                "candidate": sorted(set(predicted)),
            },
        })

    groups = {"constructed": [], "natural": [], "all": cases}
    for row in cases:
        groups[row["group"]].append(row)
    return {
        "manifest_sha256": sha256(raw_manifest),
        "manifest_lf_sha256": FROZEN_MANIFEST,
        "candidate_sha256": candidate_hash,
        "unit": "Unique case-sensitive symbol per utterance. Micro P/R/F1. Exact match includes negatives.",
        "undefined_metrics": None,
        "baselines": {
            "beta": "No structured extraction: empty symbol set for every utterance.",
            "explicit_latin": EXPLICIT.pattern,
        },
        "scores": {
            group: {variant: score(rows, variant) for variant in VARIANTS}
            for group, rows in groups.items() if rows
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-root", type=Path, default=ROOT / ".local/corpus")
    parser.add_argument("--constructed-only", action="store_true", help="Run without the private cache")
    parser.add_argument("--candidate-sha256", default=FROZEN_CANDIDATE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate(args.cache_root, args.constructed_only, args.candidate_sha256)
    filename = "constructed-evaluation.json" if args.constructed_only else "evaluation.json"
    output = args.output or ROOT / ".local/variable-study" / filename
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["scores"], indent=2))


if __name__ == "__main__":
    main()
