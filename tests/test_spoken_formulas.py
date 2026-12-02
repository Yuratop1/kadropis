import unittest

from variables import recognize_variables


class FormulaTranscripts(unittest.TestCase):
    def test_distinguishes_conditional_particle_from_b(self):
        for text, expected in {
            "Коэффициент бы показывал сдвиг.": [],
            "Коэффициент бы и не показывал сдвиг.": [],
            "Число бы показывает, где прямая пересекает оси игрек.": ["b", "y"],
            "Коэффициент бы показывает наклон.": ["b"],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)

    def test_distinguishes_cyrillic_preposition_from_coefficient_c(self):
        self.assertEqual(
            recognize_variables("Найдём коэффициент а с точностью до сотых.", from_speech=True),
            ["a"],
        )
        self.assertEqual(
            recognize_variables("Коэффициент с точностью до сотых известен.", from_speech=True),
            [],
        )
        self.assertEqual(
            recognize_variables("Находим коэффициенты а, бэ и с.", from_speech=True),
            ["a", "b", "c"],
        )

    def test_long_exponent(self):
        self.assertEqual(recognize_variables("y = " + "x" + 20000 * "²", from_speech=True), ["y", "x"])
        self.assertEqual(recognize_variables("y = слово" + 20000 * "²", from_speech=True), ["y"])

    def test_coefficient_list_in_asr(self):
        self.assertEqual(
            recognize_variables("Посмотрим на коэффициенты а, бы и цэ.", from_speech=True),
            ["a", "b", "c"],
        )

    def test_compact_multiplication_and_powers(self):
        self.assertEqual(
            recognize_variables("Дискриминант равен b² − 4ac.", from_speech=True),
            ["b", "a", "c"],
        )
        self.assertEqual(
            recognize_variables("Формула y = kx + b.", from_speech=True),
            ["y", "k", "x", "b"],
        )

    def test_reads_number_and_two_factors_before_spoken_relation(self):
        self.assertEqual(recognize_variables("Тогда 2ab у нас равно восьми.", from_speech=True), ["a", "b"])
        self.assertEqual(recognize_variables("Взяли 2 шт.", from_speech=True), [])
        self.assertEqual(recognize_variables("Линейная функция: y равно КX плюс B.", from_speech=True), ["y", "k", "x", "b"])

    def test_distinguishes_discriminant_and_cyrillic_preposition(self):
        self.assertEqual(recognize_variables("Найдём дискриминант d, затем вычтем с квадрата b.", from_speech=True),
                         ["D", "b"])

    def test_case_and_russian_equal_sign(self):
        self.assertEqual(
            recognize_variables("Разность X и x равна нулю. Здесь а равно трём.", from_speech=True),
            ["X", "x", "a"],
        )

    def test_reads_asr_capitalization_in_spoken_polynomials_and_quotients(self):
        for text, expected in {
            "Получается многочлен АX плюс B.": ["a", "x", "b"],
            "Второй множитель AX плюс Б может равняться нулю.": ["a", "x", "b"],
            "Делим -B на А.": ["b", "a"],
            "Минус B, делённое на А.": ["b", "a"],
            "Разность X и x равна нулю.": ["X", "x"],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)
        self.assertEqual(recognize_variables("X + B"), ["X", "B"])

    def test_reads_cyrillic_operands_in_spoken_arithmetic(self):
        for text, expected in {
            "А плюс Б равно С.": ["a", "b"],
            "Прописная А минус Б.": ["A", "b"],
            "Б в квадрате.": ["b"],
            "А, плюс был бы ещё один корень.": [],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)
        self.assertEqual(recognize_variables("А плюс Б.", from_speech=False), [])

    def test_reads_operations_and_substitution_from_speech(self):
        for text, expected in {
            "А плюс бы возьмёт на себя всю работу.": [],
            "А минус бы, конечно, не помешал.": [],
            "А плюс бы равно трём.": ["a", "b"],
            "а\tплюс\tбы в кубе": ["a", "b"],
            "Получим икс квадрат плюс бы делённое на два.": ["x", "b"],
            "Сначала А умножаем на скобку, потом Б умножаем на скобку.": ["a", "b"],
            "Вместо А и Б подставим числа.": ["a", "b"],
            "Уравнение аэкс в квадрате плюс бэикс равно нулю.": ["a", "x", "b"],
            "В квадратном уравнении икс в квадрате плюс бэкс равно нулю.": ["x"],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)

    def test_discards_point_labels_and_non_symbols(self):
        for text, expected in {
            "В точке A функция y равна нулю.": ["y"],
            "Из пункта b машина выехала со скоростью 60 километров в час.": [],
            "Даже если бы мы нашли формулу, мы бы начали с равным количеством чисел.": [],
            "Можно взять хотя бы два числа.": [],
            "У меня A это вариант ответа.": [],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(recognize_variables(text, from_speech=True), expected)


if __name__ == "__main__":
    unittest.main()
