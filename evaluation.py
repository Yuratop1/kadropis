"""Score frozen lesson selections against annotations and manual reviews."""

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import urlopen

VARIANTS = ("uniform", "rules", "trained")
SPLITS = ("train", "dev", "test")
MIT_PILOT = "MITRES18-009F15_1_6b_Solve_By_Integrating_Factor"
ANNOTATION_LISTS = ("boundaries", "topics", "explanations", "useful_frames", "terms")
WORD = re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*", re.UNICODE)


def tokens(text):
    return WORD.findall(text.casefold().replace("ё", "е"))


def match_boundaries(predicted, expected, tolerance=5):
    """Maximum-cardinality one-to-one matching on the sorted time axis."""
    predicted = sorted(predicted)
    expected = sorted(expected)
    match_count = pred_index = ref_index = 0
    while pred_index < len(predicted) and ref_index < len(expected):
        delta = predicted[pred_index] - expected[ref_index]
        if delta < -tolerance:
            pred_index += 1
        elif delta > tolerance:
            ref_index += 1
        else:
            match_count += 1
            pred_index += 1
            ref_index += 1
    return match_count


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def valid_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def check_times(times, lower, upper, label, *, endpoints=False):
    for value in times:
        if not valid_number(value) or not lower <= value <= upper:
            raise ValueError(f"Invalid {label} time: {value!r}")
        if not endpoints and value in (lower, upper):
            raise ValueError(f"Invalid {label} endpoint: {value!r}")


def span(entry, duration, label):
    start, end = entry["start"], entry["end"]
    check_times((start, end), 0, duration, label, endpoints=True)
    if start >= end:
        raise ValueError(f"Invalid {label} interval: {(start, end)!r}")
    return start, end


def nearly_repeated(words, earlier):
    if words == earlier:
        return True
    if min(len(words), len(earlier)) < 5:
        return False
    union = set(words) | set(earlier)
    return len(set(words) & set(earlier)) / len(union) >= 0.8


def term_hits(terms, transcript, duration):
    if transcript is None:
        return 0, 0
    cues = []
    for cue in transcript:
        start, end = span(cue, duration, "transcript")
        cues.append((start, end, tokens(cue["text"])))
    cues.sort(key=lambda cue: cue[0])
    hits = 0
    for term in terms:
        start, end = span(term, duration, "term")
        phrase = tokens(term["text"])
        if not phrase:
            raise ValueError("Term text must contain words")
        heard = [
            word
            for cue_start, cue_end, words in cues
            if cue_start < end and cue_end > start
            for word in words
        ]
        hits += any(heard[i : i + len(phrase)] == phrase for i in range(len(heard)))
    return hits, len(terms)


def score(lesson, prediction, mode, budget, tolerance):
    duration = lesson["duration"]
    if not valid_number(duration) or duration <= 0:
        raise ValueError("Lesson duration must be positive")
    expected = lesson["boundaries"]
    predicted = prediction["boundaries"]
    check_times(expected, 0, duration, "annotated boundary")
    check_times(predicted, 0, duration, "predicted boundary")
    if len(set(expected)) != len(expected):
        raise ValueError("Annotated boundaries must be unique")
    counts = Counter(
        boundary_matches=match_boundaries(predicted, expected, tolerance),
        boundary_predictions=len(predicted),
        boundary_annotations=len(expected),
    )
    sections = prediction["sections"]
    bullets = {}
    seen = []
    word_count = 0
    for section_index, section in enumerate(sections):
        start, end = span(section, duration, "section")
        word_count += len(tokens(section["title"]))
        frame = section.get("frame")
        if frame is not None:
            frame_time = frame["time"]
            counts["frames"] += 1
            counts["aligned_frames"] += (
                valid_number(frame_time) and start <= frame_time <= end
            )
        for bullet_index, bullet in enumerate(section["bullets"]):
            words = tokens(bullet)
            bullets[(section_index, bullet_index)] = words
            counts["duplicates"] += bool(words) and any(
                nearly_repeated(words, earlier) for earlier in seen
            )
            seen.append(words)
            word_count += len(words)
    counts["bullets"] = len(bullets)
    counts["lessons"] = 1
    counts["budget_used"] = len(sections) if mode == "slides" else word_count
    counts["within_budget"] = counts["budget_used"] <= budget

    topics = set()
    for topic in lesson["topics"]:
        span(topic, duration, "topic")
        topic_id = topic["id"]
        if topic_id in topics:
            raise ValueError(f"Duplicate topic id: {topic_id}")
        topics.add(topic_id)
    reviewed = set()
    covered = set()
    for review in prediction.get("review", []):
        key = (review["section"], review["bullet"])
        if key in reviewed or key not in bullets:
            raise ValueError(f"Invalid or duplicate review index: {key}")
        faithful, relevant = review["faithful"], review["relevant"]
        if type(faithful) is not bool or type(relevant) is not bool:
            raise ValueError("Manual review values must be booleans")
        if "standalone" in review:
            standalone = review["standalone"]
            if type(standalone) is not bool:
                raise ValueError("Manual standalone review must be a boolean")
            counts["standalone_reviewed"] += 1
            counts["standalone"] += standalone
        review_topics = set(review["topics"])
        if review_topics - topics:
            raise ValueError(f"Unknown review topics: {sorted(review_topics - topics)}")
        if faithful and relevant:
            covered.update(review_topics)
        reviewed.add(key)
        counts["faithful"] += faithful
        counts["irrelevant"] += not relevant
    counts["reviewed"] = len(reviewed)
    if len(reviewed) == len(bullets):
        counts["covered_topics"] = len(covered)
        counts["topics"] = len(topics)

    transcript = prediction.get("transcript")
    counts["term_hits"], counts["terms"] = term_hits(
        lesson.get("terms", []), transcript, duration
    )
    counts["transcripts"] = int(transcript is not None)
    elapsed = prediction.get("elapsed_seconds")
    if elapsed is not None and (not valid_number(elapsed) or elapsed < 0):
        raise ValueError("Processing time must be non-negative")
    return counts, elapsed


def summarize(rows):
    counts = Counter()
    times = []
    for row, elapsed in rows:
        counts.update(row)
        if elapsed is not None:
            times.append(elapsed)
    precision = ratio(counts["boundary_matches"], counts["boundary_predictions"])
    recall = ratio(counts["boundary_matches"], counts["boundary_annotations"])
    return {
        "boundary_precision": precision,
        "boundary_recall": recall,
        "boundary_f1": ratio(
            2 * counts["boundary_matches"],
            counts["boundary_predictions"] + counts["boundary_annotations"],
        ),
        "topic_coverage": ratio(counts["covered_topics"], counts["topics"]),
        "duplicate_bullet_rate": ratio(counts["duplicates"], counts["bullets"]),
        "irrelevant_bullet_rate": ratio(counts["irrelevant"], counts["reviewed"]),
        "faithful_bullet_rate": ratio(counts["faithful"], counts["reviewed"]),
        "standalone_bullet_rate": ratio(
            counts["standalone"], counts["standalone_reviewed"]
        ),
        "standalone_review_coverage": ratio(
            counts["standalone_reviewed"], counts["bullets"]
        ),
        "review_coverage": ratio(counts["reviewed"], counts["bullets"]),
        "frame_alignment": ratio(counts["aligned_frames"], counts["frames"]),
        "within_budget_rate": ratio(counts["within_budget"], counts["lessons"]),
        "term_miss_rate": ratio(counts["terms"] - counts["term_hits"], counts["terms"]),
        "median_processing_seconds": median(times) if times else None,
        "timed_lessons": len(times),
        "counts": dict(counts),
    }


def manifest_settings(manifest):
    mode, budget = manifest["mode"], manifest["budget"]
    if mode not in ("slides", "words") or type(budget) is not int or budget <= 0:
        raise ValueError("Specify mode slides or words and a positive integer budget")

    split_by = manifest.get("split_by", "author")
    if split_by not in ("author", "lesson"):
        raise ValueError("split_by must be author or lesson")
    ids = set()
    authors = {}
    author_names = {}
    unknown_authors = []
    split_counts = Counter()
    for lesson in manifest["lessons"]:
        lesson_id, author, part = lesson["id"], lesson.get("author"), lesson["split"]
        if lesson_id in ids:
            raise ValueError(f"Duplicate lesson id: {lesson_id}")
        if part not in SPLITS:
            raise ValueError(f"Unknown split for lesson {lesson_id}: {part}")
        if author is not None and not isinstance(author, str):
            raise ValueError(f"Invalid author for lesson {lesson_id}")
        author = " ".join((author or "").split())
        if author:
            key = author.casefold()
            author_names.setdefault(key, author)
            authors.setdefault(key, set()).add(part)
        else:
            unknown_authors.append(lesson_id)
        ids.add(lesson_id)
        split_counts[part] += 1
    overlap = sorted(
        author_names[key] for key, parts in authors.items() if len(parts) > 1
    )
    if overlap and split_by == "author":
        raise ValueError(f"Same author occurs across splits: {', '.join(overlap)}")
    return mode, budget, ids, split_counts, split_by, overlap, sorted(unknown_authors)


def compare(manifest, split="test", tolerance=5):
    if split not in SPLITS:
        raise ValueError(f"Unknown split: {split}")
    if not valid_number(tolerance) or tolerance < 0:
        raise ValueError("Tolerance must be non-negative")
    mode, budget, ids, split_counts, split_by, overlap, unknown_authors = (
        manifest_settings(manifest)
    )
    target_lessons = [
        lesson for lesson in manifest["lessons"] if lesson["split"] == split
    ]
    for lesson in target_lessons:
        require_annotation(lesson)

    data = manifest.get("predictions", {})
    if set(data) - ids:
        raise ValueError(f"Unknown prediction ids: {sorted(set(data) - ids)}")
    rows = {variant: [] for variant in VARIANTS}
    lesson_reports = {}
    for lesson in target_lessons:
        lesson_id = lesson["id"]
        predictions = data.get(lesson_id, {})
        lesson_reports[lesson_id] = {}
        for variant in VARIANTS:
            if variant not in predictions:
                raise ValueError(f"Missing {variant} prediction for {lesson_id}")
            try:
                result = score(lesson, predictions[variant], mode, budget, tolerance)
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"{lesson_id}/{variant}: {error}") from error
            rows[variant].append(result)
            lesson_reports[lesson_id][variant] = summarize([result])
    if not lesson_reports:
        raise ValueError(f"No lessons in split: {split}")
    return {
        "split": split,
        "split_counts": dict(split_counts),
        "split_by": split_by,
        "authors_across_splits": overlap,
        "unknown_author_lessons": unknown_authors,
        "author_isolation_verified": (
            split_by == "author" and len(split_counts) > 1 and not unknown_authors
        ),
        "tolerance_seconds": tolerance,
        "mode": mode,
        "budget": budget,
        "variants": {variant: summarize(results) for variant, results in rows.items()},
        "lessons": lesson_reports,
    }


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def mit_split(registry):
    """Freeze an order-independent split of the verified MIT source registry."""
    items = {row["id"]: row for row in registry["items"]}
    if len(items) != 19 or len(registry["items"]) != 19 or MIT_PILOT not in items:
        raise ValueError(
            "MIT split requires 19 unique registry IDs including the pilot"
        )
    ordered = sorted(
        set(items) - {MIT_PILOT},
        key=lambda value: (hashlib.sha256(value.encode("utf-8")).hexdigest(), value),
    )
    planned = dict.fromkeys(ordered[:11], "train")
    planned.update(dict.fromkeys([MIT_PILOT, *ordered[11:14]], "dev"))
    planned.update(dict.fromkeys(ordered[14:], "test"))
    lessons = []
    for lesson_id, part in sorted(
        planned.items(), key=lambda pair: (SPLITS.index(pair[1]), pair[0])
    ):
        item = items[lesson_id]
        lessons.append(
            {
                "id": lesson_id,
                "title": item["title"],
                "author": item["author"],
                "source_url": item["source_url"],
                "split": part,
                "duration": item["duration_seconds"],
                "media": None,
                "annotation_status": "pending",
                "speech_clear": None,
                "visuals_readable": None,
                "annotator": None,
                "notes": None,
                **dict.fromkeys(ANNOTATION_LISTS),
            }
        )
    return {
        "subject": registry["subject"],
        "course": registry["course"],
        "split_by": "lesson",
        "mode": "slides",
        "budget": 6,
        "lessons": lessons,
    }


def validate_download(entry):
    lesson_id = entry["id"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.() -]{0,159}", lesson_id):
        raise ValueError(f"Invalid lesson filename: {lesson_id!r}")
    url = urlsplit(entry["video_url"])
    if (
        url.scheme != "https"
        or url.netloc != "archive.org"
        or not url.path.startswith("/download/MITRES18-009F15/")
        or not url.path.endswith(".mp4")
    ):
        raise ValueError(f"Unexpected MIT archive URL for {lesson_id}")
    if (
        type(entry["bytes"]) is not int
        or entry["bytes"] < 1
        or not re.fullmatch(r"[a-f0-9A-F]{32}", entry["md5"])
    ):
        raise ValueError(f"Invalid verified size or checksum for {lesson_id}")


def valid_media_file(path, entry):
    if not path.is_file() or path.stat().st_size != entry["bytes"]:
        return False
    with path.open("rb") as source:
        checksum = hashlib.file_digest(source, "md5").hexdigest()
    return checksum == entry["md5"].lower()


def fetch_media(registry, directory, lesson_id=None):
    entries = [entry for entry in registry["items"] if lesson_id in (None, entry["id"])]
    if not entries or len({entry["id"].casefold() for entry in entries}) != len(
        entries
    ):
        raise ValueError("Select at least one lesson with a unique ID")
    for entry in entries:
        validate_download(entry)
    directory.mkdir(parents=True, exist_ok=True)
    result = {"downloaded": 0, "reused": 0}
    for entry in entries:
        destination = directory / f"{entry['id']}.mp4"
        if valid_media_file(destination, entry):
            result["reused"] += 1
            continue
        with NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as output:
            temporary = Path(output.name)
            try:
                with urlopen(entry["video_url"], timeout=30) as source:
                    remaining = entry["bytes"]
                    while remaining and (
                        chunk := source.read(min(1024 * 1024, remaining))
                    ):
                        output.write(chunk)
                        remaining -= len(chunk)
                    if source.read(1):
                        raise ValueError(f"Invalid size for {entry['id']}")
                output.close()
                if not valid_media_file(temporary, entry):
                    raise ValueError(f"Invalid size or checksum for {entry['id']}")
                temporary.replace(destination)
            finally:
                output.close()
                temporary.unlink(missing_ok=True)
        result["downloaded"] += 1
    return result


def require_annotation(lesson):
    if "annotation_status" not in lesson:
        return
    complete = (
        lesson["annotation_status"] == "complete"
        and lesson.get("speech_clear") is True
        and lesson.get("visuals_readable") is True
        and isinstance(lesson.get("annotator"), str)
        and lesson["annotator"].strip()
        and all(isinstance(lesson.get(key), list) for key in ANNOTATION_LISTS)
        and lesson["topics"]
    )
    if not complete:
        raise ValueError(f"Manual annotation incomplete for {lesson['id']}")


def importance_labels(annotation, media):
    duration = media["duration"]
    intervals = []
    for explanation in annotation["explanations"]:
        start, end = span(explanation, duration, "explanation")
        importance = explanation["importance"]
        if importance not in (0, 1):
            raise ValueError("Explanation importance must be 0 or 1")
        if importance:
            intervals.append((start, end))
    labels = []
    for sentence in media["sentences"]:
        start, end = span(sentence, duration, "sentence")
        center = (start + end) / 2
        labels.append(int(any(left <= center < right for left, right in intervals)))
    return labels


def prepare(manifest, root, split="test"):
    """Fit on train/dev and produce unreviewed predictions for dev or test."""
    mode, budget, _, split_counts, _, _, _ = manifest_settings(manifest)
    if split not in ("dev", "test"):
        raise ValueError("Prepare predictions for dev or test")
    if not all(split_counts[part] for part in {"train", "dev", split}):
        raise ValueError("Annotations must include train, dev and the prediction split")

    from selection import select, select_baseline, train_model, tune_threshold

    train, dev, target = [], [], []
    for annotation in manifest["lessons"]:
        part = annotation["split"]
        if part not in {"train", "dev", split}:
            continue
        require_annotation(annotation)
        if not annotation.get("media"):
            raise ValueError(f"Missing extracted media JSON for {annotation['id']}")
        media = read_json(root / annotation["media"])
        if annotation["duration"] != media["duration"]:
            raise ValueError(
                f"Annotation and media durations differ for {annotation['id']}"
            )
        if part == "train":
            train.append((media, importance_labels(annotation, media)))
        if part == "dev":
            dev.append((media, annotation["boundaries"]))
        if part == split:
            target.append((annotation["id"], media))

    if {label for _, labels in train for label in labels} != {0, 1}:
        raise ValueError("Training requires important and ordinary sentences")
    trained = train_model(train)
    rules_model = None
    protocol = manifest.get("selection_protocol", "tuned")
    if protocol == "tuned":
        threshold = tune_threshold(dev, tolerance=5)
        rules_model = {"threshold": threshold}
        trained = {**trained, **rules_model}
    elif protocol != "production":
        raise ValueError(f"Unknown selection protocol: {protocol}")
    predictors = {
        "uniform": lambda media: select_baseline(media, mode, budget),
        "rules": lambda media: select(media, mode, budget, model=rules_model),
        "trained": lambda media: select(media, mode, budget, model=trained),
    }
    predictions = {}
    for lesson_id, media in target:
        variants = {}
        for variant, predict in predictors.items():
            started = perf_counter()
            result = predict(media)
            variants[variant] = {
                **result,
                "elapsed_seconds": perf_counter() - started,
                "transcript": media["sentences"],
            }
        predictions[lesson_id] = variants
    return {**manifest, "predictions": predictions, "model": trained}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--split", choices=SPLITS, default="test")
    parser.add_argument("--output", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--prepare", action="store_true", help="Generate predictions from media JSON"
    )
    action.add_argument(
        "--make-mit-split",
        action="store_true",
        help="Build a blank MIT annotation form",
    )
    action.add_argument(
        "--fetch-media",
        type=Path,
        help="Download verified MIT MP4 files into this directory",
    )
    parser.add_argument("--lesson-id", help="Download only this exact registry ID")
    args = parser.parse_args()
    try:
        data = read_json(args.manifest)
        if args.make_mit_split:
            report = mit_split(data)
        elif args.fetch_media:
            report = fetch_media(data, args.fetch_media, args.lesson_id)
        elif args.prepare:
            report = prepare(data, args.manifest.parent, args.split)
        else:
            report = compare(data, args.split)
        output = json.dumps(report, ensure_ascii=True, allow_nan=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
        else:
            print(output, end="")
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(2, f"Evaluation error: {error}\n")


if __name__ == "__main__":
    main()
