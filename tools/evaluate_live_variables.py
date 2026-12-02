"""Compare symbol extraction on the same timed ASR utterances as the released beta."""

import argparse
import hashlib
import json
import re
import runpy
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.evaluate_variables import score

ROOT = Path(__file__).resolve().parents[1]
BETA = "v0.1.0-beta.2"
BETA_HASH = "a04a0e50719543db7400ed0308115eec9d51ef40a82f159869c073debab63af9"
SPOKEN_B = re.compile(r"\b(?:b|(?i:бэ))\b")


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def checked(blob, expected, label):
    if digest(blob) != expected:
        raise ValueError(f"{label} differs from its frozen SHA-256")
    return blob


def metrics(rows):
    if not rows:
        return None
    return {variant: score(rows, variant) for variant in ("beta2", "candidate")}


def evaluate(manifest, cache, candidate, candidate_hash, manifest_hash):
    spec = json.loads(checked(manifest.read_bytes(), manifest_hash, "Manifest"))
    baseline = subprocess.check_output(["git", "show", f"{BETA}:variables.py"], cwd=ROOT)
    all_rows = []
    replaced_b = []
    with TemporaryDirectory() as work:
        old = Path(work) / "old.py"
        new = Path(work) / "new.py"
        old.write_bytes(checked(baseline, BETA_HASH, BETA))
        new.write_bytes(checked(candidate.read_bytes(), candidate_hash, "Candidate"))
        beta = runpy.run_path(str(old))["recognize_variables"]
        revised = runpy.run_path(str(new))["recognize_variables"]
        for lesson in spec["lessons"]:
            media = json.loads(checked((cache / lesson["media"]).read_bytes(), lesson["media_sha256"], lesson["id"]))
            if media.get("transcript_source") != "whisper" or media.get("cues"):
                raise ValueError(f"Expected unsubtitled ASR input: {lesson['id']}")
            sentences = media["sentences"]
            if [r["sentence_index"] for r in lesson["rows"]] != list(range(len(sentences))):
                raise ValueError(f"Missing, reordered, or duplicate utterance: {lesson['id']}")
            for ref, sentence in zip(lesson["rows"], sentences, strict=True):
                text = sentence["text"]
                checked(text.encode("utf-8"), ref["text_sha256"], "Utterance")
                if any(abs(ref[key] - sentence[key]) > 0.001 for key in ("start", "end")):
                    raise ValueError(f"Speech timing mismatch at {lesson['id']} / {ref['sentence_index']}")
                ignored = set(ref.get("uncertain", []))
                if "b" in ref["expected"] and "b" not in ignored and SPOKEN_B.search(text):
                    perturbed = SPOKEN_B.sub("бы", text)
                    replaced_b.append({
                        "lesson": lesson["id"], "sentence_index": ref["sentence_index"],
                        "beta2_found_b": "b" in beta(perturbed),
                        "candidate_found_b": "b" in revised(perturbed, from_speech=True),
                    })
                all_rows.append({
                    "lesson": lesson["id"], "sentence_index": ref["sentence_index"],
                    "expected": sorted(set(ref["expected"]) - ignored),
                    "ignored": sorted(ignored), "contains_by": bool(re.search(r"\bбы\b", text, re.IGNORECASE)),
                    "b_case": ref.get("b_case"),
                    "predictions": {"beta2": sorted(set(beta(text)) - ignored),
                                    "candidate": sorted(set(revised(text, from_speech=True)) - ignored)},
                })
    if not all_rows:
        raise ValueError("No reference utterances")
    b_rows = [{"expected": [x for x in r["expected"] if x == "b"],
               "predictions": {k: [x for x in v if x == "b"] for k, v in r["predictions"].items()}}
              for r in all_rows if "b" not in r["ignored"]]
    return {
        "baseline_tag": BETA, "baseline_sha256": BETA_HASH, "candidate_sha256": candidate_hash,
        "manifest_sha256": manifest_hash, "total": metrics(all_rows),
        "per_lesson": {s["id"]: metrics([r for r in all_rows if r["lesson"] == s["id"]]) for s in spec["lessons"]},
        "lowercase_b": metrics(b_rows), "utterances_with_by": metrics([r for r in all_rows if r["contains_by"]]),
        "artificial_b_substitution": replaced_b,
        "rows": all_rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "examples/variable-live-evaluation.json")
    parser.add_argument("--cache", type=Path, default=ROOT / ".local/live-variables")
    parser.add_argument("--candidate", type=Path, default=ROOT / "variables.py")
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.manifest, args.cache, args.candidate, args.candidate_sha256, args.manifest_sha256)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["total"], indent=2))


if __name__ == "__main__":
    main()
