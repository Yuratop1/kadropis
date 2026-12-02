import unittest


class VariableRecognitionTest(unittest.TestCase):
    def recognize(self, text):
        from variables import recognize_variables

        return recognize_variables(text)

    def test_extracts_unique_symbols_in_source_order(self):
        text = "Выразим игрек через икс. Подставим икс и найдём игрек."
        self.assertEqual(self.recognize(text), ["y", "x"])

    def test_preserves_written_case_and_subscripts(self):
        self.assertEqual(self.recognize("Из F = m·a получаем F. Тогда x_1 = x₂."), ["F", "m", "a", "x_1", "x₂"])
        self.assertEqual(self.recognize("При x = 0 получаем y = b."), ["x", "y", "b"])
        self.assertEqual(self.recognize("Функция y = kx + b."), ["y", "b"])

    def test_uses_local_physical_context_to_resolve_case(self):
        text = "Обозначим силу эф, а массу эм. Скорость вэ изменяется со временем."
        self.assertEqual(self.recognize(text), ["F", "m", "v"])

    def test_ignores_units_and_names(self):
        self.assertEqual(self.recognize("Скорость составила 3 m/s, температура 20 °C. Версия альфа уже вышла."), [])
        self.assertEqual(self.recognize("Команда Икс вышла на сцену. Витамин D полезен."), [])
        self.assertEqual(self.recognize("Обсуждаем C++, скорость 2m/s и букву в названии."), [])

    def test_cyrillic_lookalikes_require_evidence(self):
        self.assertEqual(self.recognize("В уравнении х = 2у. В лесу тихо, а дома тепло."), ["x", "y"])
        self.assertEqual(self.recognize("А - это просто объяснение. В Параграфе встретился новый пример."), [])

    def test_extracts_greek_symbols_without_matching_hyphenated_names(self):
        self.assertEqual(self.recognize("Угол альфа равен бета. Альфа-версию приложения скачали."), ["α", "β"])

    def test_preserves_empty_result_for_plain_language(self):
        self.assertEqual(self.recognize(""), [])
        self.assertEqual(self.recognize("А теперь поговорим о погоде и климате."), [])

    def test_recovers_b_only_in_mathematical_speech_slots(self):
        from variables import recognize_variables

        cases = {
            "Число бы показывает, где прямая пересекает оси игрек.": ["b", "y"],
            "В примере бы равно минус двум.": ["b"],
            "Икс плюс бы.": ["x", "b"],
            "Пусть коэффициент бы отрицателен.": ["b"],
            "Число бы увеличилось, если бы поменяли коэффициент.": [],
            "Мне хотелось бы получить формулу.": [],
            "Так как бы это выглядело?": [],
            "Это уравнение имеет хотя бы один корень.": [],
            "Мы могли бы вычислить квадрат суммы.": [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)
        self.assertNotIn("b", recognize_variables("Коэффициент бы равен двум."))

    def test_recovers_symbols_in_spoken_equation_context(self):
        from variables import recognize_variables

        self.assertEqual(recognize_variables("Прик с равном нулю игрек равно b.", from_speech=True), ["x", "y", "b"])
        self.assertEqual(recognize_variables("Период равен два пи деленное на омега.", from_speech=True), ["ω"])
        self.assertEqual(recognize_variables("Скорость составила 3 m/s, температура 20 °C.", from_speech=True), [])


if __name__ == "__main__":
    unittest.main()
