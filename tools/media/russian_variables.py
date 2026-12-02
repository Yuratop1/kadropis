"""Use a second local recognizer to resolve mathematical speech."""

from __future__ import annotations

import json
import os
import re
import wave
from functools import lru_cache
from pathlib import Path
from typing import NotRequired, TypedDict

from variables import recognize_variables


class SpeechSentence(TypedDict):
    start: float
    end: float
    text: str
    speech_variables: NotRequired[list[str]]

_FORMULA_CUE = re.compile(
    r"(?<!\w)(?:плюс|минус|равн\w*|умнож\w*|деленн\w*|степен\w*|"
    r"квадрат\w*|корень\w*|коэффициент\w*|переменн\w*|уравнени\w*|"
    r"формул\w*|обознач\w*|функци\w*|икс\w*|игрек\w*)(?!\w)",
    re.IGNORECASE,
)
_WRITTEN_CUE = re.compile(r"[=+×÷]|\((?:[a-zа-яё])\)", re.IGNORECASE)
_ROOT = r"кор(?:ень|н(?:и|я|ей|ем|ю|ям|ями|ях))"
_A_COEFFICIENT = r"[aа](?:[_^]\d+|²)?"
_PAIR_PRIMARY = re.compile(
    # Whisper can write spoken «а и б» as a square. A bare A after «через»
    # also occurs in place and point names, so require explicit root naming.
    rf"\b(?:через\s+[aа](?:\^2|²)|обознач\w*\s+{_ROOT}\s+через\s+{_A_COEFFICIENT}|"
    rf"{_A_COEFFICIENT}\s+(?:[—–-]\s*)?(?:это\s+)?{_ROOT})\b",
    re.IGNORECASE,
)
_PAIR_SECONDARY = re.compile(
    r"\b(?:через\s+[aа]\s+и\s+(?:[bб]|бэ|бе)\b"
    rf"|[aа]\s+и\s+(?:[bб]|бэ|бе)\s+(?:[—–-]\s*)?(?:это\s+)?{_ROOT}\b)",
    re.IGNORECASE,
)
_B_LIST = re.compile(
    r"\bбы\s+и\s+(?:цэ|це|ц|си|[cс])\s+(?:[—–-]\s*)?(?:(?:это|его|е[её]|их)\s+)?коэффициент\w*\b",
    re.IGNORECASE,
)
_B_CONTEXT = re.compile(r"(?<!\w)(?:[bб](?:[xх]|\d+)?|бэ(?:кс)?)\b", re.IGNORECASE)
_B_OPERAND = re.compile(
    r"(?<!\w)(?:б|бе)(?=\s+(?:умнож\w*|деленн\w*|в (?:квадрат|куб)\w*)\b)",
    re.IGNORECASE,
)
_AMBIGUOUS_EVIDENCE = {
    "c": re.compile(r"(?<!\w)c(?!\w)", re.IGNORECASE),
    "e": re.compile(r"(?<!\w)e(?!\w)", re.IGNORECASE),
    "x": re.compile(r"(?<!\w)(?:[abа]?[xх](?:\d+|[²³])?|[иэ]кс\w*|аэкс\w*)\b", re.IGNORECASE),
}
_RUSSIAN = re.compile("[а-яё]", re.IGNORECASE)


def needs_second_pass(text: str) -> bool:
    return bool(_FORMULA_CUE.search(text) or _WRITTEN_CUE.search(text) or _PAIR_PRIMARY.search(text))


def additional_symbols(primary: str, alternatives: list[str]) -> list[str]:
    """Keep the original transcript and append evidence from the same interval."""
    if not needs_second_pass(primary):
        return []
    primary_symbols = recognize_variables(primary, from_speech=True)
    seen = {symbol.casefold() for symbol in primary_symbols}
    additions = {}
    b_evidence = _B_CONTEXT.search(primary)
    pair_evidence = _PAIR_PRIMARY.search(primary)
    for text in alternatives:
        if pair_evidence and "b" not in seen and _PAIR_SECONDARY.search(text):
            additions["b"] = None
            seen.add("b")
        # A named coefficient list or expression provides a role for the sound.
        if b_evidence:
            text = _B_LIST.sub(lambda match: "бэ" + match[0][2:], text)
            text = _B_OPERAND.sub("бэ", text)
        if not needs_second_pass(text):
            continue
        for symbol in recognize_variables(text, from_speech=True):
            folded = symbol.casefold()
            if folded in seen:
                continue
            # Homonyms and the frequent «икс» need evidence in both windows.
            evidence = _AMBIGUOUS_EVIDENCE.get(folded)
            if evidence and not evidence.search(primary):
                continue
            additions[symbol] = None
            seen.add(folded)
    return list(additions)


def _model_path() -> Path | None:
    configured = os.environ.get("KADROPIS_VOSK_MODEL")
    if configured == "off":
        return None
    if configured:
        return Path(configured).expanduser()
    cache = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache")
    model = cache / "VideoLessonTools" / "models" / "vosk-model-small-ru-0.22"
    return model if model.is_dir() else None


@lru_cache(maxsize=1)
def _load_model(path: Path):
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    try:
        return Model(str(path))
    except Exception as error:
        # Vosk 0.3.45 raises the base Exception class for invalid model files.
        raise RuntimeError(f"Модель Vosk не удалось открыть ({path}).") from error


def _decode(wav: wave.Wave_read, begin: float, end: float, model) -> list[str]:
    from vosk import KaldiRecognizer

    rate = wav.getframerate()
    start = min(int(begin * rate), wav.getnframes())
    remaining = min(int(end * rate), wav.getnframes()) - start
    wav.setpos(start)
    decoder = KaldiRecognizer(model, rate)
    parts = []
    while remaining > 0:
        frames = min(rate // 4, remaining)
        if decoder.AcceptWaveform(wav.readframes(frames)):
            parts.append(json.loads(decoder.Result())["text"])
        remaining -= frames
    parts.append(json.loads(decoder.FinalResult())["text"])
    return parts


def refine_variables(
    audio: Path, sentences: list[SpeechSentence], language: str, warnings: list[str], progress=None,
) -> None:
    code = language.strip().lower().replace("_", "-").split("-", 1)[0]
    if code not in {"ru", "auto", ""}:
        return
    model_path = _model_path()
    if model_path is None:
        return
    candidates = [
        row for row in sentences
        if _RUSSIAN.search(row["text"]) and needs_second_pass(row["text"])
    ]
    if not candidates:
        return
    if progress is not None:
        progress(0, "Уточнение русских обозначений")
    updates = []
    try:
        model = _load_model(model_path.resolve())
        with wave.open(str(audio), "rb") as wav:
            total = len(candidates)
            for index, row in enumerate(candidates, start=1):
                decoded = _decode(wav, row["start"], row["end"], model)
                updates.append((row, additional_symbols(row["text"], decoded)))
                if progress is not None and index < total and index * 7 // total > (index - 1) * 7 // total:
                    progress(index * 100 // total, f"Проверка обозначений · {index} из {total}")
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, wave.Error) as error:
        warnings.append(f"Дополнительное распознавание Vosk недоступно. Использована расшифровка Whisper. {error}")
        return
    for row, symbols in updates:
        if symbols:
            row["speech_variables"] = symbols
    if progress is not None:
        progress(100, "Русские обозначения проверены")
