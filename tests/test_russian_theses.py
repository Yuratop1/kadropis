import unittest

from selection import select
from studio import word_count


def spoken_lesson(texts, *, source="whisper"):
    return {
        "duration": len(texts) * 3 + 1,
        "transcript_source": source,
        "sentences": [
            {"start": i * 3, "end": i * 3 + 2, "text": text}
            for i, text in enumerate(texts)
        ],
    }


class RussianThesisTests(unittest.TestCase):
    def test_slide_prefers_statements_to_chatter_questions_and_restarts(self):
        content = [
            "Медиана треугольника соединяет вершину с серединой противоположной стороны.",
            "Медианы треугольника пересекаются в одной точке.",
            "Точка пересечения делит каждую медиану в отношении два к одному.",
        ]
        lesson = spoken_lesson([
            "Ну что, это наш канал, подписывайтесь на канал!",
            "Что это такое, медиана, медиана?",
            "Медиана треугольника, медиана треугольника, например…",
            *content,
        ])
        (section,) = select(lesson, "slides", 1)["sections"]
        self.assertEqual(section["bullets"], content)
        self.assertEqual(section["bullet_sources"], lesson["sentences"][3:])

    def test_short_deictic_line_does_not_spend_budget_before_named_result(self):
        result = "Сумма внешних углов выпуклого многоугольника равна 360 градусам."
        lesson = spoken_lesson([
            "Вот это называется углом.",
            "А сколько здесь получается?",
            result,
        ])
        sections = select(lesson, "words", 12)["sections"]
        self.assertIn(result, sections[0]["bullets"])
        self.assertLessEqual(word_count(sections), 12)

    def test_unfinished_asr_clause_loses_to_complete_statement(self):
        incomplete = "Касательная определяется как прямая, которая проходит через точку и"
        content = [
            "Секущая пересекает окружность в двух различных точках.",
            "Касательная касается окружности в единственной точке.",
            "Радиус, проведенный в точку касания, перпендикулярен касательной.",
        ]
        lesson = spoken_lesson([incomplete, *content])
        (section,) = select(lesson, "slides", 1)["sections"]
        self.assertEqual(section["bullets"], content)

    def test_caption_path_keeps_existing_selection(self):
        lesson = spoken_lesson([
            "Что это такое, медиана?",
            "Медиана проведена из вершины треугольника.",
        ], source="subtitles")
        self.assertIn(lesson["sentences"][0]["text"], select(lesson, "slides", 1)["sections"][0]["bullets"])
