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
    def test_slide_budget_reveals_more_distinct_source_details(self):
        lesson = spoken_lesson([
            "Медиана треугольника соединяет вершину с серединой противоположной стороны.",
            "Медианы треугольника пересекаются в одной точке.",
            "Точка пересечения делит каждую медиану в отношении два к одному.",
            "Медиана делит треугольник на два равновеликих треугольника.",
            "Медианы равностороннего треугольника совпадают с высотами.",
            "В прямоугольном треугольнике медиана к гипотенузе равна половине гипотенузы.",
        ])
        short = select(lesson, "slides", 1)
        detailed = select(lesson, "slides", 3)
        self.assertEqual(short["boundaries"], detailed["boundaries"])
        self.assertEqual(len(short["sections"]), 1)
        self.assertEqual(len(detailed["sections"]), 3)
        sources = [item for section in detailed["sections"] for item in section["bullet_sources"]]
        self.assertEqual(sources, lesson["sentences"])
        for section in detailed["sections"]:
            self.assertTrue(all(section["start"] <= s["start"] < s["end"] <= section["end"]
                                for s in section["bullet_sources"]))

    def test_large_budget_does_not_turn_repeats_into_slides(self):
        detail = "Площадь квадрата равна произведению двух равных сторон."
        lesson = spoken_lesson([detail, "Всем привет!", detail, detail])
        result = select(lesson, "slides", 8)
        self.assertEqual([s["bullets"] for s in result["sections"]], [[detail]])
        self.assertIn("Получилось 1 из 8 слайдов", " ".join(result["warnings"]))

    def test_detail_can_use_brief_complete_facts(self):
        lesson = spoken_lesson([
            "Фотосинтез происходит на свету.",
            "Растение поглощает углекислый газ.",
            "Кислород выделяется в атмосферу.",
        ])
        result = select(lesson, "slides", 3)
        self.assertEqual([s["bullets"] for s in result["sections"]],
                         [[s["text"]] for s in lesson["sentences"]])

    def test_compact_slide_represents_each_merged_topic(self):
        groups = [
            [
                "Треугольник называется равнобедренным при равенстве двух сторон.",
                "Углы при основании равнобедренного треугольника равны.",
                "Высота равнобедренного треугольника определяется проведенной медианой.",
            ],
            ["Теперь рассмотрим площадь круга.", "Площадь круга растет с квадратом его радиуса."],
            ["Перейдем к объему шара.", "Объем шара растет с кубом радиуса."],
        ]
        lesson = spoken_lesson([text for group in groups for text in group])
        lesson["duration"] = 135
        starts = (4, 17, 26, 48, 57, 91, 105)
        for sentence, start in zip(lesson["sentences"], starts):
            sentence.update(start=start, end=start + 4)
        result = select(lesson, "slides", 1)
        self.assertEqual(result["boundaries"], [48, 91])
        (section,) = result["sections"]
        self.assertTrue(all(set(group).intersection(section["bullets"]) for group in groups))

    def test_bullet_source_retains_acoustically_confirmed_symbols(self):
        lesson = spoken_lesson(["Второй коэффициент показывает наклон прямой."])
        lesson["sentences"][0]["speech_variables"] = ["b"]
        (section,) = select(lesson, "slides", 1)["sections"]
        self.assertEqual(section["bullet_sources"][0]["speech_variables"], ["b"])

    def test_short_summary_keeps_the_rule_instead_of_contextless_result(self):
        rule = "Квадратный корень из произведения равен произведению корней множителей."
        detached = "И равно это произведение 40."
        lesson = spoken_lesson([rule, detached])
        (section,) = select(lesson, "words", 13)["sections"]
        self.assertEqual(section["bullets"], [rule])
        self.assertLessEqual(word_count([section]), 13)

    def test_short_article_reserves_words_for_all_major_topics(self):
        area = "Площадь круга растёт с квадратом его радиуса."
        volume = "Объём шара растёт с кубом радиуса."
        lesson = spoken_lesson([
            (
                "Равнобедренный треугольник — это треугольник, в котором две стороны имеют одну и ту же "
                "длину, а углы, лежащие напротив этих двух сторон, равны между собой."
            ),
            (
                "Равносторонний треугольник — это треугольник, у которого все три стороны имеют "
                "одинаковую длину, а каждый внутренний угол всегда равен шестидесяти градусам."
            ),
            "Углы при основании равнобедренного треугольника равны.",
            "Теперь рассмотрим площадь круга.",
            area,
            "Перейдём к объёму шара.",
            volume,
        ])
        lesson["duration"] = 135
        for sentence, start in zip(lesson["sentences"], (4, 17, 26, 48, 57, 91, 105), strict=True):
            sentence.update(start=start, end=start + 4)

        for budget in (55, 125):
            with self.subTest(budget=budget):
                result = select(lesson, "words", budget)
                self.assertEqual(result["boundaries"], [48, 91])
                self.assertEqual(len(result["sections"]), 3)
                sources = [item for section in result["sections"] for item in section["bullet_sources"]]
                self.assertIn(sources[0], lesson["sentences"][:3])
                self.assertEqual([s["text"] for s in sources[-2:]], [area, volume])
                self.assertEqual(sources, [s for s in lesson["sentences"] if s in sources])
                self.assertLessEqual(word_count(result["sections"]), budget)

    def test_short_article_drops_subjectless_equality(self):
        rule = "Квадратный корень из сорока девяти равен семи."
        lesson = spoken_lesson([rule, "Также равен 5.7."])
        (section,) = select(lesson, "words", 55)["sections"]
        self.assertEqual(section["bullets"], [rule])

    def test_short_article_extract_preserves_full_audio_utterance(self):
        rule = "Площадь круга растёт с квадратом его радиуса."
        lesson = spoken_lesson([
            f"Рассмотрим, что дальше будет на уроке. {rule} Теперь посмотрим другой пример."
        ])
        source = lesson["sentences"][0]
        source["speech_variables"] = ["r"]
        (section,) = select(lesson, "words", 12)["sections"]
        self.assertEqual(section["bullets"], [rule])
        self.assertEqual(section["bullet_sources"], [source])
        self.assertLessEqual(word_count([section]), 12)

    def test_short_article_keeps_a_conclusion_after_a_neutral_introduction(self):
        law = "выталкивающая сила равна весу вытесненной жидкости."
        conclusion = f"Таким образом, мы можем сделать вывод, что {law}"
        lesson = spoken_lesson([
            "Начнём с наблюдений и вопросов.",
            "Давайте попробуем получить результат экспериментально.",
            conclusion,
        ])
        (section,) = select(lesson, "words", 13)["sections"]
        self.assertEqual(section["bullets"], [law])
        self.assertEqual(section["bullet_sources"], [lesson["sentences"][2]])

    def test_short_article_does_not_detach_a_pronoun_from_its_referent(self):
        lesson = spoken_lesson([
            "Материал пропускает воду, но задерживает взвешенные частицы.",
            "Можно сделать вывод, что он задерживает частицы при медленном потоке.",
        ])
        (section,) = select(lesson, "words", 12)["sections"]
        self.assertEqual(section["bullets"], [lesson["sentences"][0]["text"]])

    def test_article_preserves_negation_attribution_and_conditions(self):
        examples = [
            "По этим показаниям мы не можем сделать вывод, что сила тока всегда возрастает.",
            "Наблюдатель ошибочно считает, что мы можем сказать, что континентальность климата возрастает.",
            "Если сопротивление постоянно, мы получаем, что сила тока возрастает при увеличении напряжения.",
            "Неверное предположение: не всегда можно использовать эту формулу.",
            "Допустим, не всегда можно извлечь корень из свободного члена.",
        ]
        for text in examples:
            with self.subTest(text=text):
                (section,) = select(spoken_lesson([text]), "words", 55)["sections"]
                self.assertEqual(section["bullets"], [text])

    def test_short_article_retains_the_operation_and_the_limit_of_the_method(self):
        computation = "Из 25 извлекаем квадратный корень и получаем 5."
        limit = "не всегда можно извлечь корень из свободного члена."
        complete = f"Обратите внимание, {limit}"
        lesson = spoken_lesson([
            "Может быть кому-то известно, но это на опережение.",
            computation,
            "Так это было первое действие, а потом будет второе.",
            complete,
        ])
        (section,) = select(lesson, "words", 20)["sections"]
        self.assertEqual(section["bullets"], [computation, limit])
        self.assertEqual(section["bullet_sources"], [lesson["sentences"][1], lesson["sentences"][3]])

    def test_short_summary_distinguishes_a_definition_from_incidental_eto(self):
        definition = "Изотопы — это атомы одного элемента с разным числом нейтронов."
        lesson = spoken_lesson([
            "Я тогда ещё не понимал, что это означает.",
            "Давайте сейчас более внимательно всё это разберём.",
            "Понятие изотопа — это очень важная часть по отношению к",
            definition,
        ])
        sections = select(lesson, "words", 14)["sections"]
        self.assertEqual([bullet for sec in sections for bullet in sec["bullets"]], [definition])

    def test_short_article_prefers_useful_rule_to_cheap_meta_and_fragments(self):
        rule = "Испарение ускоряется при нагревании, потому что молекулы жидкости движутся быстрее."
        lesson = spoken_lesson([
            "Более подробно поговорим позже.",
            "Теперь давайте перейдём к следующему примеру.",
            "Допустим, будем считать так.",
            "Которые двигались до этого.",
            rule,
        ])
        sections = select(lesson, "words", 13)["sections"]
        self.assertEqual([bullet for s in sections for bullet in s["bullets"]], [rule])
        self.assertLessEqual(word_count(sections), 13)

    def test_short_article_keeps_self_contained_procedure(self):
        rule = "Чтобы найти среднюю скорость, разделите весь путь на полное время движения."
        lesson = spoken_lesson(["Рассмотрим простую схему.", rule, "Поехали дальше."], source="subtitles")
        (section,) = select(lesson, "words", 14)["sections"]
        self.assertEqual(section["bullets"], [rule])
        self.assertEqual(section["bullet_sources"], [lesson["sentences"][1]])

    def test_impossibly_small_word_budget_keeps_informative_empty_state(self):
        lesson = spoken_lesson(["Фильтрация отделяет взвесь от жидкости."])
        result = select(lesson, "words", 1)
        self.assertEqual(result["sections"], [])
        self.assertTrue(result["warnings"])

    def test_short_article_avoids_recognizer_loops_and_empty_asides(self):
        lesson = spoken_lesson([
            "Если добавится коэффициент, то берём икс, то берём икс, то берём икс.",
            "Ну, короче, вы поняли, это какое-то свойство.",
            "Квадрат скорости пропорционален кинетической энергии при постоянной массе.",
        ])
        (section,) = select(lesson, "words", 55)["sections"]
        self.assertEqual(section["bullets"], [lesson["sentences"][2]["text"]])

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
