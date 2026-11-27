import json
import re
import unittest
from copy import deepcopy

from selection import (
    _Choice,
    _Topic,
    select,
    select_baseline,
    train_model,
    tune_threshold,
)


def example_lesson():
    return {
        "duration": 120,
        "sentences": [
            {"start": 2, "end": 12, "text": "Вектор — это направленный отрезок."},
            {"start": 13, "end": 24, "text": "Длину вектора называют модулем вектора."},
            {"start": 28, "end": 40, "text": "Например, вектор задают две координаты."},
            {"start": 44, "end": 58, "text": "Координаты определяют положение вектора."},
            {"start": 62, "end": 72, "text": "Матрица — это прямоугольная таблица чисел."},
            {"start": 74, "end": 84, "text": "Размер матрицы задают строки и столбцы."},
            {"start": 91, "end": 100, "text": "Например, квадратная матрица имеет две строки и два столбца."},
            {"start": 102, "end": 116, "text": "Столбцы и строки определяют размер матрицы."},
        ],
        "frames": [
            {"time": 3, "path": "vectors.png", "ocr": "Вектор"},
            {"time": 62, "path": "matrices.png", "ocr": "Матрица"},
        ],
        "pauses": [60],
    }


def visible_words(sections):
    words = 0
    for section in sections:
        for line in [section["title"], *section["bullets"]]:
            words += len(re.findall(r"[^\W_]+(?:[-’'][^\W_]+)*", line))
    return words


class SelectionTests(unittest.TestCase):
    def test_dependent_bullet_brings_its_preceding_source_into_a_full_slide(self):
        anchor = {
            "start": 2.2,
            "end": 5.4,
            "text": "Две координатные оси пересекаются в одной точке.",
        }
        dependent = {"start": 6.1, "end": 9.5, "text": "Она называется началом координат."}
        lesson = {
            "duration": 45,
            "sentences": [
                {"start": 35, "end": 39, "text": "Масштаб означает отношение длин."},
                dependent,
                {"start": 20, "end": 24, "text": "Абсцисса — это первая координата."},
                anchor,
                {"start": 5.5, "end": 6, "text": "Ну вот."},
            ],
            "frames": [{"time": 4, "path": "axes.png", "ocr": "Оси"}],
        }
        model = {"threshold": 1, "weights": [0, 5, 0, 0], "bias": -3}
        (legacy,) = select(lesson, "slides", 1, model=model, include_context=False)[
            "sections"
        ]
        (section,) = select(lesson, "slides", 1, model=model)["sections"]
        self.assertEqual(legacy["bullets"][0], dependent["text"])
        self.assertEqual(section["bullet_sources"][:2], [anchor, dependent])
        self.assertEqual(
            section["bullets"], [source["text"] for source in section["bullet_sources"]]
        )
        self.assertEqual(len(section["bullets"]), 3)
        self.assertEqual(section["frame"]["path"], "axes.png")

    def test_dependent_bullet_uses_word_budget_for_context_or_standalone_source(self):
        anchor = "Оси пересекаются в нуле."
        dependent = "Это называется началом координат."
        lesson = {
            "duration": 20,
            "sentences": [
                {"start": 2, "end": 5, "text": anchor},
                {"start": 6, "end": 9, "text": dependent},
            ],
            "frames": [{"time": 2, "path": "axes.png", "ocr": "Оси"}],
        }
        for budget, expected in ((5, [anchor]), (9, [anchor, dependent])):
            with self.subTest(budget=budget):
                sections = select(lesson, "words", budget, model={"threshold": 1})["sections"]
                self.assertEqual(sections[0]["bullets"], expected)
                self.assertLessEqual(visible_words(sections), budget)

    def test_context_stays_within_a_topic_and_a_shot(self):
        lesson = {
            "duration": 40,
            "sentences": [
                {"start": 2, "end": 10, "text": "The blue sphere rolls down the ramp."},
                {"start": 11, "end": 15, "text": "This is defined as acceleration."},
            ],
            "frames": [
                {"time": 0, "path": "sphere.png", "ocr": "Blue sphere"},
                {"time": 11, "path": "motion.png", "ocr": "Acceleration"},
            ],
        }
        for frames, threshold in ((lesson["frames"], 1), ([], 0.70)):
            with self.subTest(frames=bool(frames)):
                media = {**lesson, "frames": frames}
                model = {"threshold": threshold, "weights": [0, 20, 0, 0], "bias": -30}
                current = select(media, "words", 6, model=model)
                self.assertEqual(current["boundaries"], [] if frames else [11])
                self.assertEqual(
                    current, select(media, "words", 6, model=model, include_context=False)
                )

    def test_context_prefers_the_local_occurrence_without_repeating_it(self):
        text = "Нулевая точка задаёт начало координат."
        local = {"start": 20, "end": 24, "text": text}
        dependent = {"start": 25, "end": 28, "text": "Она называется точкой отсчёта."}
        lesson = {
            "duration": 40,
            "sentences": [{"start": 2, "end": 6, "text": text}, local, dependent],
        }
        model = {"threshold": 1, "weights": [0, 5, 0, 0], "bias": -3}
        (section,) = select(lesson, "slides", 1, model=model)["sections"]
        self.assertEqual(section["bullet_sources"], [local, dependent])

    def test_whisper_limits_weak_boundaries_without_splitting_sentences(self):
        lesson = {
            "duration": 400,
            "transcript_source": "whisper",
            "sentences": [
                {"start": i * 40, "end": i * 40 + 12, "text": text}
                for i, text in enumerate((
                    "Velocity measures displacement over time.",
                    "An integral accumulates a quantity.",
                    "Triangles have three sides.",
                    "Copper conducts electric current.",
                    "Every isotope has a characteristic mass.",
                    "A telescope focuses distant light.",
                    "An allele can be dominant.",
                    "The atmosphere reduces incoming radiation.",
                    "A quotient compares the dividend to the divisor.",
                ))
            ],
        }
        result = select(lesson, "slides", 4)
        self.assertEqual(len(result["boundaries"]), 3)
        self.assertEqual(result["boundaries"], select(lesson, "words", 200)["boundaries"])
        self.assertLess(len(result["boundaries"]), len(select(lesson, "slides", 4, {"threshold": .70})["boundaries"]))
        self.assertTrue(all(
            time in {row["start"] for row in lesson["sentences"]} for time in result["boundaries"]
        ))
    def test_spoken_transition_keeps_its_cue_time_and_exports_complete_sentences(self):
        before = "An accumulated charge gives the current across a capacitor."
        bridge = "That concludes charging, and now let's consider a different example."
        after = "A spring produces a restoring force proportional to displacement."
        lesson = {
            "duration": 360,
            "sentences": [
                {"start": 85, "end": 99, "text": before},
                {"start": 115, "end": 126, "text": bridge},
                {"start": 130, "end": 144, "text": after},
            ],
            "cues": [
                {"start": 85, "end": 99, "text": before},
                {"start": 115, "end": 120, "text": "That concludes charging, and"},
                {"start": 120, "end": 126, "text": "now let's consider a different example."},
                {"start": 130, "end": 144, "text": after},
            ],
            "pauses": [120],
        }
        result = select(lesson, "slides", 2)
        self.assertEqual(result["boundaries"], [120])
        self.assertEqual(len(result["sections"]), 2)
        first, second = result["sections"]
        self.assertEqual(first["end"], second["start"])
        self.assertIn(bridge, first["bullets"] + second["bullets"])
        self.assertEqual(select(lesson, "slides", 2, model={"threshold": 0.95})["boundaries"], [])

    def test_slides_limit_chronology_and_frame_alignment(self):
        lesson = example_lesson()
        snapshot = deepcopy(lesson)
        model = {"threshold": 0.80}
        result = select(lesson, "slides", 2, model=model)
        sections = result["sections"]
        self.assertEqual(set(result), {"sections", "boundaries", "warnings"})
        self.assertEqual(len(sections), 2)
        self.assertEqual([section["title"] for section in sections], ["Вектор", "Матрица"])
        self.assertEqual(sections, sorted(sections, key=lambda section: section["start"]))
        self.assertEqual(result, select(lesson, "slides", 2, model=model))
        self.assertEqual(lesson, snapshot)

        starts = {sentence["text"]: sentence["start"] for sentence in lesson["sentences"]}
        output_starts = []
        for section in sections:
            self.assertEqual(
                set(section), {"title", "start", "end", "bullets", "bullet_sources", "frame"}
            )
            self.assertTrue(section["title"])
            self.assertTrue(section["bullets"])
            self.assertIn(section["frame"], lesson["frames"])
            time = section["frame"]["time"]
            self.assertLessEqual(section["start"], time)
            self.assertLess(time, section["end"])
            for bullet in section["bullets"]:
                self.assertIn(bullet, starts)
                output_starts.append(starts[bullet])
        self.assertEqual(output_starts, sorted(output_starts))
        self.assertTrue(any(time < 60 for time in output_starts))
        self.assertTrue(any(time > 60 for time in output_starts))
        self.assertEqual(len(select(lesson, "slides", 1, model=model)["sections"]), 1)

    def test_three_slides_cover_the_middle_even_when_outer_topics_score_higher(self):
        texts = [
            "Окружность — это замкнутая плоская кривая.",
            "Диаметр — это хорда, проходящая через центр.",
            "На рисунке показан равнобедренный треугольник.",
            "По чертежу определим высоту трапеции.",
            "Отметим вершины многоугольника.",
            "Сравним площади заштрихованных прямоугольников.",
            "По формуле найдём длину диагонали.",
            "Медиана — это отрезок от вершины до середины стороны.",
            "Биссектриса — это луч, делящий угол пополам.",
        ]
        duration = len(texts) * 36
        lesson = {
            "duration": duration,
            "sentences": [
                {"start": i * 36, "end": i * 36 + 10, "text": text}
                for i, text in enumerate(texts)
            ],
            "frames": [
                {"time": i * 36, "path": f"topic{i}.png", "ocr": text.split()[0]}
                for i, text in enumerate(texts)
            ],
        }
        model = {"threshold": 0.1, "weights": [0, 6, 0, 0], "bias": -3}
        result = select(lesson, "slides", 3, model=model)
        sections, boundaries = result["sections"], result["boundaries"]
        self.assertEqual(len(sections), 3)
        self.assertGreater(len(boundaries) + 1, len(sections))
        self.assertEqual(boundaries, select(lesson, "slides", 9, model=model)["boundaries"])
        self.assertEqual(boundaries, sorted(set(boundaries)))
        for boundary in boundaries:
            self.assertTrue(0 < boundary < duration)
            self.assertFalse(any(s["start"] < boundary < s["end"] for s in lesson["sentences"]))

        edges = [0, *boundaries, duration]
        self.assertIn(sections[0]["bullets"][0], texts[:3])
        self.assertTrue(set(sections[1]["bullets"]).intersection(texts[3:6]))
        self.assertIn(sections[2]["bullets"][-1], texts[6:])
        for section in sections:
            self.assertIn(section["start"], edges)
            self.assertIn(section["end"], edges)
            self.assertIn(section["frame"], lesson["frames"])
            self.assertLessEqual(section["start"], section["frame"]["time"])
            self.assertLess(section["frame"]["time"], section["end"])
        self.assertEqual(sections[0]["end"], sections[1]["start"])
        self.assertEqual(sections[1]["end"], sections[2]["start"])

    def test_unreliable_ocr_falls_back_to_a_title_grounded_in_speech(self):
        lesson = {
            "duration": 30,
            "sentences": [
                {"start": 1, "end": 8, "text": "Вектор — это направленный отрезок."},
                {"start": 9, "end": 16, "text": "Вектор обладает длиной и направлением."},
                {"start": 17, "end": 26, "text": "Вектор можно разложить по координатным осям."},
            ],
        }
        for noise in ("nee", "iLt)>", "SSE)F", "SC)"):
            with self.subTest(noise=noise):
                frame = {"time": 2, "path": "vector.png", "ocr": noise}
                lesson["frames"] = [frame]
                (section,) = select(lesson, "slides", 1)["sections"]
                self.assertEqual(section["frame"], frame)
                title_words = set(re.findall(r"[^\W_]+", section["title"].casefold()))
                speech_words = set(re.findall(r"[^\W_]+", " ".join(section["bullets"]).casefold()))
                self.assertIn("вектор", title_words)
                self.assertLessEqual(title_words, speech_words)

    def test_word_budget_counts_titles_and_keeps_whole_definition(self):
        definition = "Матрица — это прямоугольная таблица чисел."
        lesson = {
            "duration": 30,
            "sentences": [{"start": 4, "end": 25, "text": definition}],
            "frames": [{"time": 5, "path": "matrix.png", "ocr": "Матрица"}],
            "pauses": [],
        }
        roomy = select(lesson, "words", 30)["sections"]
        self.assertEqual([bullet for section in roomy for bullet in section["bullets"]], [definition])
        total = visible_words(roomy)
        for budget in (0, 1, 5, total - 1, total):
            with self.subTest(budget=budget):
                sections = select(lesson, "words", budget)["sections"]
                self.assertLessEqual(visible_words(sections), budget)
                for section in sections:
                    self.assertEqual(section["bullets"], [definition])
        self.assertEqual(select(lesson, "words", 5)["sections"], [])

    def test_deduplicates_repeated_explanations(self):
        text = "Вектор — это направленный отрезок."
        lesson = {
            "duration": 30,
            "sentences": [
                {"start": 1, "end": 7, "text": text},
                {"start": 9, "end": 15, "text": text + "!"},
                {"start": 18, "end": 27, "text": "Модуль равен длине вектора."},
            ],
            "frames": [],
            "pauses": [],
        }
        sections = select(lesson, "words", 100)["sections"]
        bullets = [bullet.rstrip(".!") for section in sections for bullet in section["bullets"]]
        self.assertEqual(bullets.count(text.rstrip(".")), 1)
        self.assertTrue(all(section["frame"] is None for section in sections))

    def test_near_duplicates_are_removed_but_different_numbers_are_retained(self):
        first = "Для построения графика значение координаты точки на горизонтальной оси равно 5."
        similar = "Для построения графика значение координаты точки на горизонтальной оси равно 5 единицам."
        changed = first.replace("5", "6")
        lesson = {
            "duration": 30,
            "sentences": [
                {"start": 1, "end": 7, "text": first},
                {"start": 9, "end": 15, "text": similar},
                {"start": 18, "end": 27, "text": changed},
            ],
        }
        model = {"weights": [0, 0, 0, 0], "bias": 2, "threshold": 1}
        sections = select(lesson, "words", 100, model=model)["sections"]
        bullets = [bullet for section in sections for bullet in section["bullets"]]
        self.assertIn(changed, bullets)
        self.assertEqual(sum(bullet in (first, similar) for bullet in bullets), 1)

    def test_different_equation_signs_are_not_duplicates(self):
        negative, positive = "x = -1", "x = 1"
        lesson = {
            "duration": 10,
            "sentences": [
                {"start": 0, "end": 4, "text": negative},
                {"start": 4, "end": 9, "text": positive},
            ],
        }
        neutral_model = train_model([(lesson, [1, 1])])
        sections = select(lesson, "words", 20, model=neutral_model)["sections"]
        self.assertEqual([bullet for section in sections for bullet in section["bullets"]], [negative, positive])

    def test_word_budget_covers_every_topic_when_shorter_bullets_fit(self):
        texts = [
            "Круг это плоская фигура",
            "Круг фигура",
            "Клетка это живая единица",
            "Клетка единица",
            "Дробь прошли",
        ]
        lesson = {
            "duration": 90,
            "sentences": [
                {"start": start, "end": start + 1, "text": text}
                for start, text in zip((0, 5, 30, 35, 60), texts)
            ],
        }
        model = {"threshold": 0.1, "weights": [0, 6, 0, 0], "bias": -4}
        sections = select(lesson, "words", 10, model=model)["sections"]
        self.assertEqual([section["start"] for section in sections], [0, 30, 60])
        self.assertLessEqual(visible_words(sections), 10)
        self.assertEqual(
            [bullet for section in sections for bullet in section["bullets"]],
            [texts[1], texts[3], texts[4]],
        )

    def test_one_for_one_replacement_increases_total_importance(self):
        lesson = {
            "sentences": [
                {"text": "Кратко"},
                {"text": "Более полное объяснение"},
            ],
        }
        topic = _Topic(0, 10, [0, 1], [], "Тема")
        scores = [0.50, 0.85]
        choice = _Choice(lesson, [topic], [0, 0], scores, [{}, {}], "words", 4)

        choice.fill()
        self.assertEqual(choice.selected, {0})
        self.assertEqual(choice.spent, 2)
        greedy_score = sum(scores[index] for index in choice.selected)

        choice.improve()
        self.assertEqual(choice.selected, {1})
        self.assertEqual(choice.spent, 4)
        self.assertGreater(sum(scores[index] for index in choice.selected), greedy_score)

    def test_empty_lesson_and_zero_budget(self):
        empty = {"duration": 0, "sentences": [], "frames": [], "pauses": []}
        result = select(empty, "slides", 3)
        self.assertEqual(result["sections"], [])
        self.assertEqual(result["boundaries"], [])
        self.assertIsInstance(result["warnings"], list)
        self.assertEqual(select(example_lesson(), "slides", 0)["sections"], [])

    def test_rejects_invalid_lesson_timestamps(self):
        cases = (
            ("sentences", "start", -1),
            ("sentences", "end", 0),
            ("sentences", "end", float("nan")),
            ("frames", "time", 121),
        )
        for collection, field, value in cases:
            with self.subTest(collection=collection, field=field, value=value):
                lesson = example_lesson()
                lesson[collection][0][field] = value
                with self.assertRaises(ValueError):
                    select(lesson, "slides", 2)

    def test_uniform_cuts_and_weighted_baseline(self):
        lesson = example_lesson()
        uniform = select_baseline(lesson, "slides", 3)
        self.assertEqual(uniform["boundaries"], [40, 80])
        self.assertLessEqual(len(uniform["sections"]), 3)
        self.assertEqual(
            select_baseline(lesson, "slides", 3, strategy="weighted"),
            select(lesson, "slides", 3, include_context=False),
        )
        self.assertEqual(
            select_baseline(lesson, "slides", 3, strategy="rules"),
            select_baseline(lesson, "slides", 3, strategy="weighted"),
        )

    def test_uniform_keeps_long_explanation_across_equal_interval_boundary(self):
        short = "Скаляр характеризуется величиной."
        long = "Вектор определяется двумя координатами на плоскости."
        endpoint = {"time": 120, "path": "last.png", "ocr": "Вектор"}
        lesson = {
            "duration": 120,
            "sentences": [
                {"start": 18, "end": 30, "text": short},
                {"start": 35, "end": 95, "text": long},
            ],
            "frames": [endpoint],
        }
        result = select_baseline(lesson, "slides", 2, strategy="uniform")
        self.assertEqual(result["boundaries"], [60])
        first, second = result["sections"]
        self.assertEqual(first["bullets"], [short])
        self.assertIsNone(first["frame"])
        self.assertEqual(second["bullets"], [long])
        self.assertLessEqual(second["start"], 35)
        self.assertGreaterEqual(second["end"], 95)
        self.assertEqual(second["frame"], endpoint)
        self.assertEqual(second["end"], endpoint["time"])

    def test_tuned_threshold_finds_annotated_transition(self):
        lesson = example_lesson()
        threshold = tune_threshold([(lesson, [60])], tolerance=5)
        result = select(lesson, "slides", 3, model={"threshold": threshold})
        self.assertEqual(len(result["boundaries"]), 1)
        self.assertLessEqual(abs(result["boundaries"][0] - 60), 5)
        self.assertFalse(any(
            sentence["start"] < boundary < sentence["end"]
            for sentence in lesson["sentences"]
            for boundary in result["boundaries"]
        ))

    def test_training_model_round_trips_and_preserves_label_alignment(self):
        lesson = example_lesson()
        labels = [1, 0, 1, 0, 1, 0, 1, 0]
        model = train_model([(lesson, labels)])
        reversed_lesson = deepcopy(lesson)
        reversed_lesson["sentences"].reverse()
        reversed_model = train_model([(reversed_lesson, labels[::-1])])
        restored = json.loads(json.dumps(model, allow_nan=False))
        self.assertEqual(model, restored)
        self.assertEqual(model, reversed_model)
        selected = select(lesson, "slides", 2, model=model)
        self.assertTrue(selected["sections"])
        self.assertEqual(selected, select(lesson, "slides", 2, model=restored))
        self.assertNotEqual(model, train_model([(lesson, [1 - label for label in labels])]))

    def test_training_labels_change_which_explanation_is_selected(self):
        definition = "Вектор — это направленный отрезок прямой."
        example = "Например, координаты вектора равны двум."
        lesson = {
            "duration": 10,
            "sentences": [
                {"start": 0, "end": 4, "text": definition},
                {"start": 4, "end": 9, "text": example},
            ],
            "frames": [{"time": 0, "path": "vectors.png", "ocr": "Вектор"}],
            "pauses": [],
        }
        for labels, expected in (([1, 0], definition), ([0, 1], example)):
            with self.subTest(labels=labels):
                model = train_model([(lesson, labels)])
                sections = select(lesson, "words", 6, model=model)["sections"]
                bullets = [bullet for section in sections for bullet in section["bullets"]]
                self.assertEqual(bullets, [expected])

    def test_training_rejects_missing_or_non_binary_labels_and_empty_data(self):
        lesson = example_lesson()
        count = len(lesson["sentences"])
        for examples in ([], [(lesson, [1])], [(lesson, [0] * (count - 1) + [2])]):
            with self.subTest(examples=examples), self.assertRaises(ValueError):
                train_model(examples)


if __name__ == "__main__":
    unittest.main()
