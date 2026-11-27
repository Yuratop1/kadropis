import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation import compare, match_boundaries


class CorpusTests(unittest.TestCase):
    def test_mit_split_is_reproducible_and_has_no_unmarked_empty_annotations(self):
        from collections import Counter

        from evaluation import mit_split, read_json

        examples = Path(__file__).resolve().parents[1] / "examples"
        registry = read_json(examples / "corpus-sources.json")
        planned = mit_split(registry)
        self.assertEqual(planned, read_json(examples / "mit-split.json"))
        self.assertEqual(
            planned, mit_split({**registry, "items": registry["items"][::-1]})
        )
        lessons = planned["lessons"]
        self.assertEqual(len({lesson["id"] for lesson in lessons}), 19)
        self.assertEqual(
            Counter(lesson["split"] for lesson in lessons),
            {"train": 11, "dev": 4, "test": 4},
        )
        pilot = next(row for row in lessons if "_1_6b_" in row["id"])
        self.assertEqual(pilot["split"], "dev")
        self.assertTrue(all(row["topics"] is None for row in lessons))
        with self.assertRaisesRegex(ValueError, "Manual annotation incomplete"):
            compare(planned)

    def test_download_validates_and_reuses_local_files(self):
        from io import BytesIO
        from unittest.mock import patch

        from evaluation import fetch_media

        registry = {
            "items": [
                {
                    "id": "test",
                    "video_url": "https://archive.org/download/MITRES18-009F15/test.mp4",
                    "bytes": 3,
                    "md5": "900150983cd24fb0d6963f7d28e17f72",
                }
            ]
        }
        with TemporaryDirectory() as temp, patch("evaluation.urlopen") as request:
            root = Path(temp)
            request.return_value = BytesIO(b"xyz")
            with self.assertRaisesRegex(ValueError, "checksum"):
                fetch_media(registry, root)
            self.assertEqual(list(root.iterdir()), [])
            request.return_value = BytesIO(b"abc")
            self.assertEqual(
                fetch_media(registry, root), {"downloaded": 1, "reused": 0}
            )
            request.reset_mock()
            self.assertEqual(
                fetch_media(registry, root), {"downloaded": 0, "reused": 1}
            )
            request.assert_not_called()


def manifest():
    lesson = {
        "id": "lesson",
        "author": "teacher",
        "split": "test",
        "duration": 60,
        "boundaries": [30],
        "topics": [
            {"id": "start", "start": 0, "end": 30},
            {"id": "end", "start": 30, "end": 60},
        ],
        "terms": [{"text": "ось", "start": 0, "end": 10}],
    }
    prediction = {
        "boundaries": [26, 33],
        "elapsed_seconds": 4,
        "transcript": [{"start": 1, "end": 4, "text": "Ось координат."}],
        "sections": [
            {
                "title": "График",
                "start": 0,
                "end": 30,
                "frame": {"time": 32},
                "bullets": [
                    "Тезис учителя",
                    "Тезис учителя.",
                    "Постороннее утверждение",
                ],
            }
        ],
        "review": [
            {
                "section": 0,
                "bullet": 0,
                "faithful": True,
                "relevant": True,
                "topics": ["start"],
            },
            {
                "section": 0,
                "bullet": 1,
                "faithful": True,
                "relevant": True,
                "topics": ["start"],
            },
            {
                "section": 0,
                "bullet": 2,
                "faithful": False,
                "relevant": False,
                "topics": [],
            },
        ],
    }
    predictions = {
        name: deepcopy(prediction) for name in ("uniform", "rules", "trained")
    }
    return {
        "mode": "words",
        "budget": 6,
        "lessons": [lesson],
        "predictions": {"lesson": predictions},
    }


class EvaluationTests(unittest.TestCase):
    def test_matching_maximizes_pairs_without_reusing_annotations(self):
        self.assertEqual(match_boundaries([10, 14, 17], [14, 18], 5), 2)
        self.assertEqual(match_boundaries([25.0, 25.1, 35.0], [30], 5), 1)
        self.assertEqual(match_boundaries([24.9, 35.1], [30], 5), 0)

    def test_reports_counts_and_ratios_without_masking_bad_output(self):
        row = compare(manifest())["variants"]["uniform"]
        self.assertEqual(row["boundary_precision"], 0.5)
        self.assertEqual(row["boundary_recall"], 1)
        self.assertEqual(row["topic_coverage"], 0.5)
        self.assertAlmostEqual(row["duplicate_bullet_rate"], 1 / 3)
        self.assertAlmostEqual(row["irrelevant_bullet_rate"], 1 / 3)
        self.assertAlmostEqual(row["faithful_bullet_rate"], 2 / 3)
        self.assertEqual(row["frame_alignment"], 0)
        self.assertEqual(row["within_budget_rate"], 0)
        self.assertEqual(row["term_miss_rate"], 0)
        self.assertEqual(row["median_processing_seconds"], 4)

    def test_unreviewed_outputs_leave_manual_metrics_unknown(self):
        data = manifest()
        data["predictions"]["lesson"]["uniform"]["review"] = []
        row = compare(data)["variants"]["uniform"]
        self.assertIsNone(row["topic_coverage"])
        self.assertIsNone(row["faithful_bullet_rate"])
        self.assertEqual(row["review_coverage"], 0)
        self.assertIsNone(row["standalone_bullet_rate"])
        self.assertEqual(row["standalone_review_coverage"], 0)

    def test_standalone_is_reviewed_independently_from_fidelity(self):
        data = manifest()
        review = data["predictions"]["lesson"]["uniform"]["review"]
        review[0]["standalone"] = False
        review[2]["standalone"] = True
        row = compare(data)["variants"]["uniform"]
        self.assertEqual(row["standalone_bullet_rate"], 0.5)
        self.assertAlmostEqual(row["standalone_review_coverage"], 2 / 3)
        self.assertEqual(row["counts"]["budget_used"], 7)
        review[2]["standalone"] = "yes"
        with self.assertRaisesRegex(ValueError, "standalone"):
            compare(data)

    def test_blank_transcript_reports_missed_annotated_terms(self):
        data = manifest()
        data["predictions"]["lesson"]["uniform"]["transcript"] = []
        self.assertEqual(compare(data)["variants"]["uniform"]["term_miss_rate"], 1)

    def test_cross_split_authors_are_rejected(self):
        data = manifest()
        data["lessons"].append(
            {"id": "same-author", "author": " Teacher ", "split": "train"}
        )
        with self.assertRaisesRegex(ValueError, "author"):
            compare(data)

    def test_explicit_lesson_split_reports_authors_across_splits(self):
        data = manifest()
        data["split_by"] = "lesson"
        data["lessons"].append(
            {"id": "same-author", "author": "teacher", "split": "train"}
        )
        report = compare(data)
        self.assertEqual(report["split_by"], "lesson")
        self.assertEqual(report["authors_across_splits"], ["teacher"])
        self.assertFalse(report["author_isolation_verified"])

    def test_author_isolation_requires_known_authors_in_multiple_splits(self):
        data = manifest()
        self.assertFalse(compare(data)["author_isolation_verified"])
        data["lessons"].append({"id": "train-1", "author": " ", "split": "train"})
        report = compare(data)
        self.assertFalse(report["author_isolation_verified"])
        self.assertEqual(report["unknown_author_lessons"], ["train-1"])
        data["lessons"][-1]["author"] = "second teacher"
        self.assertTrue(compare(data)["author_isolation_verified"])

    def test_one_variant_cannot_omit_a_test_lesson(self):
        data = manifest()
        del data["predictions"]["lesson"]["trained"]
        with self.assertRaisesRegex(ValueError, "trained"):
            compare(data)


class PreparationTests(unittest.TestCase):
    def test_builds_comparable_predictions_from_precomputed_media(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from evaluation import prepare

        data = manifest()
        data["lessons"][0]["media"] = "test.json"
        base = deepcopy(data["lessons"][0])
        data["lessons"] += [
            dict(base, id=part, author=part, split=part, media=part + ".json")
            for part in ("train", "dev")
        ]
        data["lessons"][1]["explanations"] = [{"start": 0, "end": 10, "importance": 1}]
        media = {
            "duration": 60,
            "sentences": [
                {"start": 1, "end": 8, "text": "Первая тема — координатная ось."},
                {"start": 38, "end": 50, "text": "Далее ищем точку на этой оси."},
            ],
            "pauses": [30],
            "frames": [],
        }
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for lesson in data["lessons"]:
                (root / lesson["media"]).write_text(json.dumps(media), encoding="utf-8")
            prepared = prepare(data, root)
            production = prepare({**data, "selection_protocol": "production"}, root)
        self.assertEqual(set(prepared["predictions"]), {"lesson"})
        self.assertIn("model", prepared)
        self.assertIn("threshold", prepared["model"])
        self.assertNotIn("threshold", production["model"])
        from selection import select

        self.assertEqual(
            production["predictions"]["lesson"]["rules"]["sections"],
            select(media, data["mode"], data["budget"])["sections"],
        )
        for result in prepared["predictions"]["lesson"].values():
            self.assertEqual(result["transcript"], media["sentences"])
            self.assertGreaterEqual(result["elapsed_seconds"], 0)
            self.assertNotIn("review", result)
        self.assertEqual(compare(prepared)["split"], "test")

    def test_preparation_does_not_reuse_an_author_across_splits(self):
        from pathlib import Path

        from evaluation import prepare

        data = manifest()
        data["lessons"].append(
            {"id": "same-author", "author": "teacher", "split": "train"}
        )
        with self.assertRaisesRegex(ValueError, "author"):
            prepare(data, Path("."))
