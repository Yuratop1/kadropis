"""Local preparation of a video lesson. All public times are seconds from playback start."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from array import array
from pathlib import Path

from tools.media.frames import frames
from tools.media.russian_variables import SpeechSentence, refine_variables
from tools.media.speech import transcribe


class MediaError(RuntimeError):
    """A media input or local tool could not produce usable lesson data."""


def _tool(name: str, candidates: list[Path]) -> str | None:
    override = os.environ.get(name.upper() + "_BINARY")
    if override:
        resolved = shutil.which(override)
        if not resolved:
            raise MediaError(f"{name.upper()}_BINARY указывает на недоступную программу: {override}")
        return resolved
    return shutil.which(name) or next((str(path) for path in candidates if path.is_file()), None)


def _ffmpeg() -> str:
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    cache = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache"))
    binary = _tool("ffmpeg", [
        cache / "VideoLessonTools" / "ffmpeg" / "bin" / exe,
        Path.home() / ".agent-reach" / "tools" / "ffmpeg" / "bin" / exe,
    ])
    if not binary:
        raise MediaError("FFmpeg не найден. Укажите путь к ffmpeg в FFMPEG_BINARY или добавьте его в PATH.")
    return binary


def _run(args: list, operation: str) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            args, check=False, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
        )
    except OSError as exc:
        raise MediaError(f"{operation}: {exc}") from exc
    if result.returncode:
        raise MediaError(f"{operation}: {result.stderr.strip()[-1200:] or result.returncode}")
    return result


def _number(value) -> float:
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) else 0.0
    except (ValueError, TypeError):
        return 0.0


def _probe(binary: str, video: Path) -> tuple[float, bool]:
    exe = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    ffprobe = _tool("ffprobe", [Path(binary).with_name(exe)])
    source = ["-protocol_whitelist", "file,pipe", "-i", str(video)]
    if ffprobe:
        result = _run([ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", *source],
                      "Не удалось прочитать параметры видео")
        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        if not any(s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams):
            raise MediaError("В файле нет видеодорожки.")
        has_audio = any(s["codec_type"] == "audio" for s in streams)
        duration = _number(data.get("format", {}).get("duration"))
    else:
        # Map an actual video stream (uppercase V skips cover art). No frame decoding is needed.
        result = _run([binary, "-hide_banner", "-nostdin", *source, "-map", "0:V:0", "-frames:v", "0",
                       "-c:v", "copy", "-f", "null", "-"], "Не удалось прочитать видеодорожку")
        match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", result.stderr)
        duration = 0.0 if not match else int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])
        has_audio = bool(re.search(r"Stream #0:\d+[^\n]*: Audio:", result.stderr))
    if duration <= 0:
        # Browser recordings may omit the container duration. Read packet times without decoding.
        result = _run([binary, "-v", "error", "-nostdin", *source, "-map", "0:V:0", "-map", "0:a:0?",
                       "-c", "copy", "-progress", "pipe:1", "-f", "null", "-"], "Не удалось измерить длительность")
        times = re.findall(r"^out_time_us=(\d+)", result.stdout, re.MULTILINE)
        duration = max(map(int, times), default=0) / 1_000_000
    if duration <= 0:
        raise MediaError("Не удалось определить положительную длительность видео.")
    return duration, has_audio


_STAMP = r"(?:\d{1,}:)?\d{2}:\d{2}[.,]\d{1,3}"
_TIMING = re.compile(rf"^\s*({_STAMP})\s*-->\s*({_STAMP})(?:\s+.*)?$")


def _timestamp(stamp: str) -> float:
    fields = stamp.replace(",", ".").split(":")
    seconds = float(fields[-1])
    minutes = int(fields[-2])
    if seconds >= 60 or (len(fields) == 3 and minutes >= 60):
        raise MediaError(f"Недопустимая временная метка: {stamp}")
    return seconds + minutes * 60 + (int(fields[0]) * 3600 if len(fields) == 3 else 0)


def _subtitles(path: Path) -> list[dict]:
    raw = path.read_bytes()
    try:
        encoding = "utf-16" if raw.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8-sig"
        content = raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise MediaError("Сохраните субтитры SRT/VTT в UTF-8 или UTF-16 с BOM.") from exc
    cues = []
    for block in re.split(r"\n[ \t]*\n", content.strip()):
        lines = block.splitlines()
        if not lines or re.match(r"^(?:NOTE|STYLE|REGION)(?:\s|$)", lines[0]):
            continue
        for idx, line in enumerate(lines[:2]):
            match = _TIMING.fullmatch(line)
            if match:
                # Strip subtitle markup before unescaping literal angle brackets such as &lt;x&gt;.
                body = " ".join(lines[idx + 1:])
                body = re.sub(r"<br\s*/?>", " ", body, flags=re.IGNORECASE)
                body = re.sub(r"</?(?:(?:b|i|u|c|v|lang|font|ruby|rt)\b[^<>]*|\d[\d:.]*)>",
                              "", body, flags=re.IGNORECASE)
                cues.append({"start": _timestamp(match[1]), "end": _timestamp(match[2]), "text": html.unescape(body)})
                break
    return cues


_SENTENCE_END = re.compile(r"""[.!?…]+["'»”’)\]]*$""")
_SENTENCE_PART = re.compile(r"""\S.*?(?:[.!?…]+["'»”’)\]]*(?=\s|$)|$)""")


def _sentences(cues: list[dict], duration: float) -> list[SpeechSentence]:
    sentences: list[SpeechSentence] = []
    for cue in sorted(cues, key=lambda row: _number(row["start"])):
        start = max(0.0, _number(cue["start"]))
        end = min(duration, _number(cue["end"]))
        body = " ".join(cue["text"].split())
        if not body or end <= start:
            continue
        # Keep cue boundaries exact. Interpolate only when punctuation splits a single cue.
        cursor = start
        for match in _SENTENCE_PART.finditer(body):
            part = match.group()
            boundary = end if match.end() == len(body) else start + (end - start) * match.end() / len(body)
            prev = sentences[-1] if sentences else None
            # Caption line breaks often fall mid-sentence. Bound joins in unpunctuated
            # transcripts and keep separated utterances and overlapping speakers distinct.
            if (prev and not _SENTENCE_END.search(prev["text"])
                    and 0 <= cursor - prev["end"] <= 1.2
                    and boundary - prev["start"] <= 24
                    and len(prev["text"]) + len(part) + 1 <= 320):
                prev["text"] += " " + part
                prev["end"] = boundary
            else:
                sentences.append({"start": cursor, "end": boundary, "text": part})
            cursor = boundary
    return sentences


def _pauses(audio: Path, duration: float) -> list[float]:
    # RMS energy in 100-ms mono windows. Keep midpoints of internal silences >= 600 ms.
    energies = []
    with wave.open(str(audio), "rb") as src:
        count = src.getframerate() // 10
        while buf := src.readframes(count):
            samples = array("h")
            samples.frombytes(buf)
            if sys.byteorder == "big":
                samples.byteswap()
            energies.append(sum(s * s for s in samples) / len(samples))
    if not energies:
        return []
    floor = sorted(energies)[len(energies) // 10]
    full = 32768 ** 2
    threshold = min(full * 10 ** -3.2, max(full * 10 ** -4.5, floor * 4))
    last_voiced = None
    pauses = []
    for idx, energy in enumerate(energies):
        if energy <= threshold:
            continue
        if last_voiced is not None and idx - last_voiced - 1 >= 6:
            midpoint = (last_voiced + 1 + idx) / 20
            if midpoint < duration:
                pauses.append(midpoint)
        last_voiced = idx
    return pauses


def extract(video: Path, out: Path, language: str, subtitles: Path | None = None, progress=None) -> dict:
    """Prepare a lesson locally. progress(percent, message) runs synchronously."""
    def report(percent, message):
        if progress is not None:
            progress(percent, message)

    video = Path(video).resolve(strict=True)
    if not video.is_file():
        raise MediaError(f"Ожидался видеофайл: {video}")
    if subtitles is not None:
        subtitles = Path(subtitles).resolve(strict=True)
    report(0, "Проверка видео")
    binary = _ffmpeg()
    duration, has_audio = _probe(binary, video)
    if not has_audio and subtitles is None:
        raise MediaError("В видео нет аудиодорожки. Добавьте субтитры SRT/VTT.")
    warnings = []
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".media-", dir=out) as tmp:
        stage = Path(tmp)
        audio = stage / "speech.wav"
        pauses = []
        if has_audio:
            report(5, "Извлечение звука")
            _run([binary, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", str(video),
                  "-map", "0:a:0", "-ac", "1", "-af", "aresample=16000:async=1:first_pts=0",
                  "-c:a", "pcm_s16le", str(audio)], "Не удалось извлечь звук")
            report(15, "Определение пауз по энергии звука")
            pauses = _pauses(audio, duration)
        else:
            warnings.append("Аудиодорожка отсутствует. Определить паузы по звуку невозможно.")
        report(22, "Чтение субтитров" if subtitles is not None else "Локальное распознавание речи")
        cues = _subtitles(subtitles) if subtitles is not None else transcribe(audio, language)
        cues = [
            {"start": start, "end": end, "text": text}
            for cue in cues
            if (start := max(0.0, _number(cue["start"]))) < (end := min(duration, _number(cue["end"])))
            and (text := " ".join(cue["text"].split()))
        ]
        sentences = _sentences(cues, duration)
        if not sentences:
            raise MediaError("Нет текста с временными метками в пределах видео. Проверьте аудио или субтитры SRT/VTT.")
        if subtitles is None:
            refine_variables(audio, sentences, language, warnings,
                             progress=lambda p, m: report(47 + int(0.07 * p), m))
        report(55, "Поиск смены слайдов")
        chosen = frames(binary, video, stage, duration, language, warnings,
                        progress=lambda p, m: report(55 + int(0.44 * p), m))
        # Content-addressed snapshots survive repeat and concurrent extractions into the same directory.
        frame_dir = out / "frames"
        frame_dir.mkdir(exist_ok=True)
        for frame in chosen:
            src = stage / frame["path"]
            with src.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            target = frame_dir / (digest + src.suffix)
            if not target.exists():
                src.replace(target)
            frame["path"] = target.relative_to(out).as_posix()
    report(100, "Материалы урока готовы")
    return {
        "duration": duration,
        "sentences": sentences,
        # The cue-based segmenter was calibrated for timed subtitles.
        "cues": cues if subtitles is not None else [],
        "transcript_source": "subtitles" if subtitles is not None else "whisper",
        "frames": chosen,
        "pauses": pauses,
        "warnings": warnings,
    }
