import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.media.russian_variables import (
    additional_symbols,
    needs_second_pass,
    refine_variables,
)


class RussianSpeechRefinementTest(unittest.TestCase):
    def test_reads_b_as_a_coefficient_in_a_named_list(self):
        primary = "Б и це — это коэффициенты."
        self.assertIn("b", additional_symbols(primary, ["бы и це это коэффициенты"]))
        self.assertIn("b", additional_symbols(primary, ["бы и це его коэффициенты"]))
        self.assertEqual(
            additional_symbols("Как читать (k) и (b)?", ["что меняют коэффициенты к и бы"]),
            ["k", "b"],
        )

    def test_requires_context_and_respects_written_case(self):
        self.assertEqual(additional_symbols("Хотя бы один корень.", ["хотя бы один корень"]), [])
        self.assertEqual(additional_symbols("B и C – это коэффициенты.", ["бы и це это коэффициенты"]), [])
        self.assertEqual(additional_symbols("Пусть коэффициент А равен нулю.", ["икс плюс це равно нулю"]), [])
        self.assertEqual(additional_symbols("Привет всем!", ["икс в квадрате"]), [])

    def test_two_recognizers_agree_on_root_naming_context(self):
        primary = "Покажем через a^2"
        self.assertTrue(needs_second_pass(primary))
        self.assertIn("b", additional_symbols(primary, ["покажем через а и б"]))
        self.assertNotIn("b", additional_symbols(primary, ["как бы это показать"]))
        self.assertNotIn("b", additional_symbols("Это корни дерева", ["а и б это корни"]))
        self.assertIn("b", additional_symbols("Обозначим корни через а", ["обозначим корни через а и бэ"]))
        self.assertIn("b", additional_symbols("Это a² — корни.", ["а и бэ это корни"]))

    def test_letter_names_without_root_naming_context_do_not_add_b(self):
        examples = [
            ("Проехали через A на карте.", "проехали через а и бэ на карте"),
            ("Проведём прямую через A и B.", "проведём прямую через а и бэ"),
        ]
        for primary, secondary in examples:
            with self.subTest(primary=primary):
                self.assertFalse(needs_second_pass(primary))
                self.assertNotIn("b", additional_symbols(primary, [secondary]))

    def test_model_failure_leaves_primary_transcript_usable(self):
        rows = [{"start": 0.1, "end": 0.5, "text": "Б — коэффициент уравнения."}]
        warnings = []
        def invalid_model(_):
            raise Exception("Failed to create a model")  # noqa: TRY002 - Vosk raises this exact base type.

        fake_vosk = SimpleNamespace(Model=invalid_model, SetLogLevel=lambda _: None)
        with patch("tools.media.russian_variables._model_path", return_value=Path("model")), patch.dict(
            "sys.modules", {"vosk": fake_vosk},
        ):
            refine_variables(Path("sample.wav"), rows, "ru", warnings)
        self.assertNotIn("speech_variables", rows[0])
        self.assertIn("Vosk", warnings[0])

    def test_adds_only_symbols_to_eligible_sentences(self):
        with tempfile.TemporaryDirectory() as dirname:
            audio = Path(dirname) / "sample.wav"
            with wave.open(str(audio), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(32000))
            primary = "Б и це — это коэффициенты."
            rows = [
                {"start": 0.1, "end": 0.5, "text": primary},
                {"start": 0.5, "end": 1.0, "text": "Спасибо за внимание."},
                {"start": 0.5, "end": 1.0, "text": "Вернёмся к коэффициентам."},
            ]
            warnings, progress = [], []
            with patch("tools.media.russian_variables._model_path", return_value=Path("model")), patch(
                    "tools.media.russian_variables._load_model"), patch(
                    "tools.media.russian_variables._decode", return_value=["бы и це это коэффициенты"]) as decode:
                refine_variables(audio, rows, "RU_ru", warnings, progress=lambda pct, _: progress.append(pct))
            self.assertEqual(decode.call_count, 2)
            self.assertEqual(rows[0], {"start": 0.1, "end": 0.5, "text": primary, "speech_variables": ["b"]})
            self.assertNotIn("speech_variables", rows[1])
            self.assertEqual(warnings, [])
            self.assertEqual(progress, [0, 50, 100])
