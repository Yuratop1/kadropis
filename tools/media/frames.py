"""Detect visual changes and read visible text using local tools."""

import os
import re
import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

_SAMPLE_WIDTH = 96
_SAMPLE_HEIGHT = 54
_SAMPLE_BYTES = _SAMPLE_WIDTH * _SAMPLE_HEIGHT * 3
_TILE_WIDTH_BYTES = 24 * 3
_TILE_ROWS = 18
_MIN_CHANGE = 3.5
_NEAR_DUPLICATE = 2.25
_MIN_CANDIDATE_SPACING = 2.5
_MAX_SAMPLES = 1800
_MAX_FRAMES = 72
_OCR_LANGUAGES = {
    "ru": "rus", "en": "eng", "uk": "ukr", "de": "deu", "fr": "fra",
    "es": "spa", "it": "ita", "pt": "por", "zh": "chi_sim", "ja": "jpn",
    "ko": "kor", "pl": "pol", "tr": "tur", "ar": "ara", "hi": "hin",
}


def _ffmpeg(
    ffmpeg: str, args: list[str], timeout: float, operation: str,
) -> subprocess.CompletedProcess[bytes]:
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-nostats", *args],
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"FFmpeg, {operation}: {exc}") from exc
    if result.returncode:
        details = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg, {operation}: {details[-1000:]}")
    return result


def _sample_frames(ffmpeg: str, video: Path, duration: float) -> list[tuple[float, bytes]]:
    interval = max(0.5, duration / (_MAX_SAMPLES - 1))
    filters = (
        rf"select=isnan(prev_selected_t)+gte(t-prev_selected_t\,{interval:.9f}),"
        f"settb=AVTB,scale={_SAMPLE_WIDTH}:{_SAMPLE_HEIGHT}:flags=area,"
        "format=rgb24,showinfo"
    )
    inputs = [
        "-loglevel", "info", "-protocol_whitelist", "file,pipe",
        "-i", str(video), "-map", "0:V:0", "-an", "-vf", filters,
        "-frames:v", str(_MAX_SAMPLES),
    ]
    output = ["-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo", "pipe:1"]
    timeout = max(60.0, duration * 2)
    operation = "анализ кадров видео"
    try:
        result = _ffmpeg(ffmpeg, [*inputs, "-fps_mode", "passthrough", *output], timeout, operation)
    except RuntimeError as exc:
        if "Unrecognized option 'fps_mode'" not in str(exc):
            raise
        result = _ffmpeg(ffmpeg, [*inputs, "-vsync", "0", *output], timeout, operation)
    timestamps = re.findall(rb"showinfo[^\n]+\bn:\s*\d+\s+pts:\s*(-?\d+)", result.stderr)
    if not timestamps or len(result.stdout) != len(timestamps) * _SAMPLE_BYTES:
        raise RuntimeError("FFmpeg не вернул кадры с корректными временными метками.")
    return [
        (max(0, int(timestamp)) / 1_000_000, result.stdout[offset:offset + _SAMPLE_BYTES])
        for timestamp, offset in zip(timestamps, range(0, len(result.stdout), _SAMPLE_BYTES))
    ]


def _tiles(pixels: bytes) -> tuple[bytes, ...]:
    stride = _SAMPLE_WIDTH * 3
    return tuple(
        b"".join(
            pixels[row * stride + offset:row * stride + offset + _TILE_WIDTH_BYTES]
            for row in range(top, top + _TILE_ROWS)
        )
        for top in range(0, _SAMPLE_HEIGHT, _TILE_ROWS)
        for offset in range(0, stride, _TILE_WIDTH_BYTES)
    )


def _difference(first: tuple[bytes, ...], second: tuple[bytes, ...]) -> float:
    # A changed bullet often occupies only a small area on a light slide.
    return max(
        0.0 if left == right else sum(abs(a - b) for a, b in zip(left, right)) / len(left)
        for left, right in zip(first, second)
    )


def _select_frames(samples: list[tuple[float, bytes]], warnings: list[str]) -> list[float]:
    tiled = [(time, _tiles(pixels)) for time, pixels in samples]
    adjacent = [
        _difference(before, after)
        for (_, before), (_, after) in pairwise(tiled)
    ]
    candidates = []
    baseline = tiled[0][1]
    for index, (time, tiles) in enumerate(tiled[1:], 1):
        change = adjacent[index - 1]
        drift = _difference(baseline, tiles)
        preceding = adjacent[index - 2] if index > 1 else 0.0
        following = adjacent[index] if index < len(adjacent) else 0.0
        settles = following <= max(_NEAR_DUPLICATE, change / 2)
        if settles and (change >= _MIN_CHANGE or drift >= 7.0):
            stable_cut = max(preceding, following) <= _NEAR_DUPLICATE
            candidates.append((stable_cut, max(change, drift), time, tiles))
            baseline = tiles

    selected = [tiled[0]]
    ranked = sorted(candidates, key=lambda item: (not item[0], -item[1], item[2]))
    for stable_cut, _, time, tiles in ranked:
        crowded = any(
            abs(time - accepted_time) < _MIN_CANDIDATE_SPACING
            for accepted_time, _ in selected[1:]
        )
        if crowded and not stable_cut:
            continue
        if any(_difference(tiles, accepted) <= _NEAR_DUPLICATE for _, accepted in selected):
            continue
        if len(selected) == _MAX_FRAMES:
            warnings.append(f"Сохранено {_MAX_FRAMES} кадров с наиболее заметными изменениями.")
            break
        selected.append((time, tiles))
    return sorted(time for time, _ in selected)


def _prepare_ocr(language: str, warnings: list[str]) -> tuple[str, list[str]] | None:
    configured = os.environ.get("VIDEO_LESSON_TESSERACT")
    candidates = [configured] if configured else ["tesseract"]
    if not configured:
        for variable, location in (
            ("LOCALAPPDATA", "VideoLessonTools/tesseract"),
            ("ProgramFiles", "Tesseract-OCR"),
            ("ProgramFiles(x86)", "Tesseract-OCR"),
        ):
            if root := os.environ.get(variable):
                candidates.append(str(Path(root) / location / "tesseract.exe"))
    executable = next((found for path in candidates if (found := shutil.which(path))), None)
    if not executable:
        detail = f"по пути {configured}" if configured else "в PATH или локальном каталоге"
        warnings.append(
            f"Tesseract не найден {detail}. Для OCR укажите путь к программе "
            "в VIDEO_LESSON_TESSERACT."
        )
        return None
    options = []
    local_data = Path(executable).parent / "tessdata"
    if not os.environ.get("TESSDATA_PREFIX") and local_data.is_dir():
        options = ["--tessdata-dir", str(local_data)]
    try:
        listing = subprocess.run(
            [executable, *options, "--list-langs"],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=15,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        details = getattr(exc, "stderr", "") or str(exc)
        warnings.append(f"Tesseract не удалось запустить для проверки языков: {details.strip()}")
        return None

    installed = set(listing.stdout.splitlines())
    code = language.strip().lower().replace("_", "-").split("-")[0]
    requested = _OCR_LANGUAGES.get(code, code)
    if requested in installed:
        ocr_languages = requested
        if requested != "eng" and "eng" in installed:
            ocr_languages += "+eng"
    elif "eng" in installed:
        if requested not in {"", "auto", "eng"}:
            warnings.append(f"Tesseract: модель {requested} не найдена. Для OCR используется eng.")
        ocr_languages = "eng"
    else:
        warnings.append(
            f"Tesseract: модель {requested or 'eng'} не найдена. "
            "Добавьте нужный файл .traineddata в tessdata или настройте TESSDATA_PREFIX."
        )
        return None
    return executable, [*options, "-l", ocr_languages, "--psm", "11"]


def frames(
    ffmpeg: str,
    video: Path,
    out: Path,
    duration: float,
    language: str,
    warnings: list[str],
    progress=None,
) -> list[dict]:
    """Save representative visual changes to the staging directory."""
    if progress:
        progress(0, "Анализ изменений изображения")
    times = _select_frames(_sample_frames(ffmpeg, video, duration), warnings)
    ocr = _prepare_ocr(language, warnings)
    directory = out / "frames"
    directory.mkdir(parents=True, exist_ok=True)

    result = []
    for index, time in enumerate(times, 1):
        image = _ffmpeg(
            ffmpeg,
            [
                "-loglevel", "error", "-protocol_whitelist", "file,pipe",
                "-ss", f"{max(0.0, time - 0.000001):.6f}", "-i", str(video),
                "-map", "0:V:0", "-an", "-frames:v", "1",
                "-vf", "scale=w='min(1600,iw)':h=-2", "-q:v", "3",
                "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1",
            ],
            60,
            f"извлечение кадра на {time:.3f} с",
        ).stdout
        if not image:
            raise RuntimeError(f"FFmpeg не извлёк кадр на {time:.3f} с.")
        path = directory / f"{index:03d}.jpg"
        path.write_bytes(image)

        recognized = ""
        if ocr is not None:
            executable, options = ocr
            try:
                text = subprocess.run(
                    [executable, "stdin", "stdout", *options],
                    input=image, capture_output=True, check=True, timeout=30,
                )
                recognized = text.stdout.decode("utf-8", errors="replace").strip()
            except (OSError, subprocess.SubprocessError) as exc:
                stderr = getattr(exc, "stderr", b"") or b""
                details = stderr.decode("utf-8", errors="replace").strip() or str(exc)
                message = f"Tesseract: ошибка OCR кадра на {time:.3f} с. {details}"
                if not any(warning.startswith("Tesseract: ошибка OCR") for warning in warnings):
                    warnings.append(message)
        result.append({"time": time, "path": path.relative_to(out).as_posix(), "ocr": recognized})
        if progress:
            progress(25 + round(75 * index / len(times)), f"Кадры: {index}/{len(times)}")
    return result
