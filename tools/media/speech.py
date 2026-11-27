"""Local speech transcription for the video preparation pipeline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path


def transcribe(audio: Path, language: str) -> list[dict]:
    """Transcribe 16 kHz signed 16-bit mono PCM WAV into timed speech segments."""
    language_code = language.strip().lower().replace("_", "-").split("-", 1)[0]
    language_code = language_code or "auto"
    hints = (
        "Передайте субтитры .srt/.vtt или настройте whisper.cpp "
        "(WHISPER_CPP и WHISPER_MODEL) либо faster-whisper "
        "(FASTER_WHISPER_MODEL)."
    )
    if os.environ.get("FASTER_WHISPER_MODEL"):
        return _faster_whisper(audio, language_code, hints)

    executable, model = _whisper_cpp_paths()
    if executable and model:
        return _whisper_cpp(executable, model, audio, language_code, hints)

    if not (os.environ.get("WHISPER_CPP") or os.environ.get("WHISPER_MODEL")):
        try:
            return _faster_whisper(audio, language_code, hints)
        except RuntimeError as error:
            faster_error = str(error)
    else:
        faster_error = hints

    missing = []
    if not executable:
        configured = os.environ.get("WHISPER_CPP")
        missing.append(
            f"WHISPER_CPP={configured!r}"
            if configured
            else "утилита whisper-cli в PATH"
        )
    if not model:
        configured = os.environ.get("WHISPER_MODEL")
        missing.append(
            f"WHISPER_MODEL={configured!r}"
            if configured
            else "файл модели ggml-base.bin"
        )
    raise RuntimeError(
        f"Для whisper.cpp не найдено: {', '.join(missing)}. {faster_error}"
    )


def _whisper_cpp_paths() -> tuple[str | None, Path | None]:
    local_app_data = os.environ.get("LOCALAPPDATA")
    cache = Path(local_app_data) / "VideoLessonTools" if local_app_data else None
    executable = shutil.which(os.environ.get("WHISPER_CPP") or "whisper-cli")
    if executable is None and cache and not os.environ.get("WHISPER_CPP"):
        portable = cache / "whisper.cpp" / "Release" / "whisper-cli.exe"
        if portable.is_file():
            executable = str(portable)

    configured_model = os.environ.get("WHISPER_MODEL")
    if configured_model:
        models = [Path(configured_model).expanduser()]
    else:
        models = [
            Path.home() / ".cache" / "whisper.cpp" / "ggml-base.bin",
        ]
        if cache:
            models.insert(0, cache / "models" / "ggml-base.bin")
        if executable:
            models.append(Path(executable).parent / "models" / "ggml-base.bin")
    return executable, next((path for path in models if path.is_file()), None)


def _whisper_cpp(
    executable: str, model: Path, audio: Path, language: str, hints: str
) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="video-lesson-whisper-") as temporary:
        destination = Path(temporary) / "transcript"
        command = [
            executable,
            "-m",
            str(model.resolve()),
            "-f",
            str(audio.resolve()),
            "-l",
            language,
            "-ng",
            "-oj",
            "-of",
            str(destination),
        ]
        try:
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as error:
            raise RuntimeError(
                f"Не удалось запустить whisper.cpp: {error}. {hints}"
            ) from error
        output = destination.with_suffix(".json")
        if result.returncode or not output.is_file():
            diagnostics = "\n".join(result.stderr.strip().splitlines()[-5:])
            raise RuntimeError(
                f"whisper.cpp не создал расшифровку (код {result.returncode}). "
                f"{diagnostics}\n{hints}"
            )

        try:
            entries = json.loads(output.read_text(encoding="utf-8"))["transcription"]
            return [
                {
                    "start": entry["offsets"]["from"] / 1000,
                    "end": entry["offsets"]["to"] / 1000,
                    "text": entry["text"].strip(),
                }
                for entry in entries
                if entry["text"].strip()
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise RuntimeError(
                f"Некорректная расшифровка whisper.cpp: {error}. {hints}"
            ) from error


def _faster_whisper(audio: Path, language: str, hints: str) -> list[dict]:
    try:
        import numpy as np
        from faster_whisper import WhisperModel, download_model
    except (ImportError, OSError) as error:
        raise RuntimeError(
            f"Не удалось загрузить faster-whisper: {error}. {hints}"
        ) from error

    model_name = os.environ.get("FASTER_WHISPER_MODEL") or "base"
    model_directory = Path(model_name).expanduser()
    try:
        if not model_directory.is_dir():
            model_directory = Path(download_model(model_name, local_files_only=True))
        if not (model_directory / "tokenizer.json").is_file():
            raise FileNotFoundError(f"отсутствует tokenizer.json в {model_directory}")
        model = WhisperModel(
            str(model_directory),
            device="cpu",
            compute_type="int8",
            local_files_only=True,
        )
        with wave.open(str(audio), "rb") as wav:
            if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (
                16000,
                2,
                1,
            ):
                raise ValueError("ожидается WAV PCM 16 кГц, 16 бит, моно")
            samples = np.frombuffer(
                wav.readframes(wav.getnframes()), dtype="<i2"
            ).astype(np.float32)
        samples /= 32768
        segments, _ = model.transcribe(
            samples, language=None if language == "auto" else language
        )
        return [
            {"start": segment.start, "end": segment.end, "text": segment.text.strip()}
            for segment in segments
            if segment.text.strip()
        ]
    except Exception as error:
        raise RuntimeError(
            f"Ошибка локального faster-whisper (модель {model_name!r}): {error}. {hints}"
        ) from error
