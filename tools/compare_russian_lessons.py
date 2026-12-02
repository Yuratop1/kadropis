"""Compare the release and the checkout on the same frozen, unsubtitled Russian lessons."""

import argparse
import hashlib
import json
import random
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import patch

from selection import select
from studio import word_count
from tools.evaluate_variables import score
from tools.media.russian_variables import needs_second_pass, refine_variables
from variables import recognize_variables

ROOT = Path(__file__).resolve().parents[1]
BASELINES = {"beta3": "e74820b5e8e81fc8ae2769ce62fe5f7a5130b8ed",
             "beta4": "e705acbe21a26e63b9ab7c391eec8deedee222e4"}
LIMITS = (("words", 55), ("words", 125), ("slides", 1), ("slides", 8))


def published_module(name, version="beta3"):
    data = subprocess.check_output(["git", "show", f"{BASELINES[version]}:{name}.py"], cwd=ROOT)
    with TemporaryDirectory() as work:
        path = Path(work) / f"{Path(name).name}.py"
        path.write_bytes(data)
        return runpy.run_path(str(path), run_name=f"{version}_{path.stem}")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def decode_symbols(audio, sentences, recognize, refinement=None):
    rows = [dict(s) for s in sentences]
    if refinement is not None:
        needs_pass, refine = refinement
        warnings, progress = [], []
        refine(audio, rows, "ru", warnings, progress=lambda value, _: progress.append(value))
        if warnings or (any(needs_pass(s["text"]) for s in rows) and 100 not in progress):
            raise RuntimeError(f"{audio}: Vosk pass unavailable or incomplete: {warnings}")
    return [set(recognize(row["text"], from_speech=True)) | set(row.get("speech_variables", [])) for row in rows]


def collect_variables(ref, lesson, audio, decoders):
    rows = lesson["sentences"]
    if any("speech_variables" in s for s in rows):
        raise ValueError(f"{ref['id']}: primary inputs already contain second-pass symbols")
    if [r["index"] for r in ref["rows"]] != list(range(len(rows))):
        raise ValueError(f"{ref['id']}: missing, reordered or duplicate annotation")
    predictions = {v: decode_symbols(audio, rows, *args) for v, args in decoders.items()}
    cases = []
    for label, row in zip(ref["rows"], rows, strict=True):
        if any(abs(label[k] - row[k]) > 0.001 for k in ("start", "end")):
            raise ValueError(f"{ref['id']} / {label['index']}: timing differs from reference")
        ignored = set(label.get("uncertain", []))
        cases.append({
            "lesson": ref["id"], "index": label["index"],
            "expected": sorted(set(label["expected"]) - ignored), "ignored": sorted(ignored),
            "b_role": label.get("b_role"),
            "predictions": {v: sorted(values[label["index"]] - ignored) for v, values in predictions.items()},
        })
    return cases


def summary(sections, lesson, topics, mode, budget):
    indices = {(s["start"], s["end"], s["text"]): i for i, s in enumerate(lesson["sentences"])}
    chosen = []
    for section in sections:
        for text, source in zip(section["bullets"], section["bullet_sources"], strict=True):
            if text not in source["text"]:
                raise ValueError("Selected text differs from source")
            chosen.append(indices[source["start"], source["end"], source["text"]])
    words = word_count(sections)
    if sorted(chosen) != chosen or (words if mode == "words" else len(sections)) > budget:
        raise ValueError("Output exceeds budget or violates source order")
    rows = [lesson["sentences"][i] for i in chosen]
    midpoints = [(row["start"] + row["end"]) / 2 for row in rows]
    covered = [i for i, t in enumerate(topics) if any(t["start"] <= m < t["end"] for m in midpoints)]
    return {"words": words, "sections": len(sections), "source_indices": chosen,
            "covered_intervals": covered}, [{"title": s["title"], "bullets": s["bullets"]} for s in sections]


def metrics(cases, versions):
    return {version: score(cases, version) for version in versions} if cases else {}


def compare(reference, cache, comparison, review_dir, *, topics_only=False, baseline="beta3"):
    spec = json.loads(reference.read_bytes())
    old_variables = ModuleType("variables")
    old_variables.__dict__.update(published_module("variables", baseline))
    old_pass = None
    if baseline == "beta4" and not topics_only:
        # The released acoustic refiner imports its own version of the text extractor.
        with patch.dict(sys.modules, {"variables": old_variables}):
            acoustic = published_module("tools/media/russian_variables", baseline)
        old_pass = acoustic["needs_second_pass"], acoustic["refine_variables"]
    decoders = {baseline: (old_variables.recognize_variables, old_pass),
                "candidate": (recognize_variables, (needs_second_pass, refine_variables))}
    selectors = {baseline: published_module("selection", baseline)["select"], "candidate": select}
    versions = tuple(selectors)
    cases, summaries, panels, inputs = [], [], [], {}
    key = {}
    rng = random.Random(f"{checksum(reference)}:{checksum(ROOT / 'selection.py')}")
    for ref in spec["lessons"]:
        directory = cache / ref["id"]
        audio, source = directory / "audio.wav", directory / "lesson.json"
        lesson = json.loads(source.read_bytes())
        if lesson["transcript_source"] != "whisper" or lesson.get("cues"):
            raise ValueError(f"{ref['id']}: expected speech without subtitles")
        inputs[ref["id"]] = {"audio_sha256": checksum(audio), "lesson_sha256": checksum(source)}
        for field, value in inputs[ref["id"]].items():
            if field in ref and ref[field] != value:
                raise ValueError(f"{ref['id']}: {field} differs from the frozen reference")
        if not topics_only:
            cases.extend(collect_variables(ref, lesson, audio, decoders))
        for mode, budget in LIMITS:
            details = {"lesson": ref["id"], "mode": mode, "budget": budget, "topics": len(ref["topics"])}
            for version in rng.sample(versions, len(versions)):
                sections = selectors[version](lesson, mode, budget)["sections"]
                details[version], text = summary(sections, lesson, ref["topics"], mode, budget)
                if mode == "words":
                    label = f"{rng.getrandbits(64):016x}"
                    key[label] = [ref["id"], budget, version]
                    panels.append({"id": label, "topics": [t["description"] for t in ref["topics"]],
                                   "summary": text})
            summaries.append(details)
    if not summaries or (not cases and not topics_only):
        raise ValueError("Empty reference")
    b_rows = [{"expected": sorted({"b"} & set(row["expected"])),
               "predictions": {v: sorted({"b"} & set(row["predictions"][v])) for v in versions}}
              for row in cases if "b" not in row["ignored"]]
    particles = [r for r in cases if r["b_role"] == "particle" and "b" not in r["ignored"]]
    output = {"baseline_commit": BASELINES[baseline], "reference_sha256": checksum(reference), "inputs": inputs,
              "candidate_sha256": {f: checksum(ROOT / f) for f in
                                   ("selection.py", "variables.py", "tools/media/russian_variables.py")},
              "all_variables": metrics(cases, versions), "lowercase_b": metrics(b_rows, versions),
              "variables_per_lesson": {k: metrics([r for r in cases if r["lesson"] == k], versions) for k in inputs},
              "particle_only": {"rows": len(particles), "false_b": {
                  v: sum("b" in row["predictions"][v] for row in particles) for v in versions}},
              "variable_predictions": cases, "summaries": summaries}
    save(comparison, output)
    rng.shuffle(panels)
    save(review_dir / "blind.json", panels)
    save(review_dir / "key.json", key)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", choices=BASELINES, default="beta3")
    parser.add_argument("--reference", type=Path, default=ROOT / "examples/ru-dec3-reference.json")
    parser.add_argument("--cache", type=Path, default=ROOT / ".local/dec3-holdout")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/dec3-validation/comparison.json")
    parser.add_argument("--review-dir", type=Path, default=ROOT / ".local/dec3-validation")
    parser.add_argument("--topics-only", action="store_true", help="Evaluate a corpus labelled only for topic coverage")
    args = parser.parse_args()
    result = compare(args.reference, args.cache, args.output, args.review_dir,
                     topics_only=args.topics_only, baseline=args.baseline)
    print(json.dumps(result["all_variables"], indent=2))


if __name__ == "__main__":
    main()
