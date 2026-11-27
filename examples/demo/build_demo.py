"""Build the original demo lesson on Windows with Pillow and imageio-ffmpeg."""

import json
import subprocess
import tempfile
import wave
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
FONT = Path("C:/Windows/Fonts")
SIZE = (1280, 720)
LESSON = (
    (
        "Наклон прямой",
        "y = 2x + 1",
        ("k = 2", "Шаг по x: +1", "Шаг по y: +2"),
        (
            ("График линейной функции — прямая.",
             "График линейной функции — прямая."),
            ("В формуле y = kx + b число k задаёт наклон прямой.",
             "В формуле игрек равно ка икс плюс бэ число ка задаёт наклон прямой."),
            ("Если k = 2, при увеличении x на один y увеличивается на два.",
             "Если ка равно двум, при увеличении икс на один игрек увеличивается на два."),
        ),
    ),
    (
        "Пересечение с осью y",
        "y = 2x + 1",
        ("b = 1", "При x = 0 получаем y = 1.", "Точка пересечения — (0; 1)."),
        (
            ("Число b показывает, где прямая пересекает ось y.",
             "Число бэ показывает, где прямая пересекает ось игрек."),
            ("При x = 0 получаем y = b.",
             "При икс равном нулю получаем игрек равно бэ."),
            ("В нашем примере b = 1, поэтому пересечение — в точке с координатами ноль и один.",
             "В нашем примере бэ равно одному, поэтому пересечение — в точке с координатами ноль и один."),
        ),
    ),
    (
        "Прямая по двум точкам",
        "y = 2x + 1",
        ("A (0; 1)      B (1; 3)", "Отметьте две точки.", "Проведите через них прямую."),
        (
            ("Для построения прямой достаточно двух точек.",
             "Для построения прямой достаточно двух точек."),
            ("При x = 0 получаем y = 1, а при x = 1 получаем y = 3.",
             "При икс равном нулю получаем игрек равно одному, а при икс равном одному получаем игрек равно трём."),
            ("Отметим обе точки и проведём через них прямую.",
             "Отметим обе точки и проведём через них прямую."),
        ),
    ),
)


def font(size, bold=False):
    return ImageFont.truetype(str(FONT / ("arialbd.ttf" if bold else "arial.ttf")), size)


def draw_frame(index, title, formula, lines):
    ink = "#18312e"
    jade = "#076454"
    image = Image.new("RGB", SIZE, "#f7f5ec")
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((588, 52, 1228, 665), radius=28, fill="#ffffff", outline="#d9e4dc", width=2)
    pen.text((66, 77), "АЛГЕБРА  /  ЛИНЕЙНАЯ ФУНКЦИЯ", font=font(22, True), fill=jade)
    pen.text((66, 143), title, font=font(43, True), fill=ink)
    pen.rounded_rectangle((66, 231, 522, 337), radius=18, fill="#143f38")
    pen.text((101, 283), formula, font=font(45, True), fill="#ffffff", anchor="lm")
    for row, line in enumerate(lines):
        pen.text((70, 390 + row * 56), line, font=font(27, row == 0), fill=ink)
    pen.line((67, 576, 522, 576), fill="#cbdbd2", width=2)
    for section in range(3):
        x = 67 + 35 * section
        pen.rounded_rectangle((x, 604, x + 24, 612), radius=4,
                              fill=jade if section == index else "#c6d6ce")

    def point(x, y):
        return 900 + 65 * x, 410 - 65 * y

    for tick in range(-3, 5):
        x, y = point(tick, tick)
        if tick == 0:
            continue
        pen.line((x, 102, x, 618), fill="#e2ebe5", width=2)
        pen.line((644, y, 1180, y), fill="#e2ebe5", width=2)
        pen.text((x, 431), str(tick), font=font(16), fill="#526560", anchor="mt")
        pen.text((881, y), str(tick), font=font(16), fill="#526560", anchor="rm")
    pen.line((644, 410, 1180, 410), fill=ink, width=2)
    pen.line((900, 618, 900, 102), fill=ink, width=2)
    pen.polygon([(1186, 410), (1174, 405), (1174, 415)], fill=ink)
    pen.polygon([(900, 96), (895, 108), (905, 108)], fill=ink)
    pen.text((1185, 430), "x", font=font(20, True), fill=ink)
    pen.text((914, 96), "y", font=font(20, True), fill=ink)
    pen.text((879, 429), "0", font=font(16), fill=ink)
    pen.line((point(-2, -3), point(1.85, 4.7)), fill=jade, width=6)

    if index == 0:
        pen.line((point(0, 1), point(1, 1), point(1, 3)), fill="#a34e11", width=5)
        pen.text((933, 354), "+1", font=font(18, True), fill="#87400e", anchor="mt")
        pen.text((980, 280), "+2", font=font(18, True), fill="#87400e", anchor="lm")
    for x, y, label in (((0, 1, "A"), (1, 3, "B")) if index == 2 else ((0, 1, ""),)):
        px, py = point(x, y)
        pen.ellipse((px - 8, py - 8, px + 8, py + 8), fill="#a34e11", outline="#ffffff", width=2)
        if label:
            pen.text((px - 15, py - 9), label, font=font(20, True), fill=ink, anchor="rb")
    return image


def make_speech(scripts, scratch):
    power_shell = scratch / "voice.ps1"
    power_shell.write_text(
        """
param([string]$SessionDir)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$voice.SelectVoice('Microsoft Irina Desktop')
$voice.Rate = -1
$lines = Get-Content -Encoding UTF8 -LiteralPath (Join-Path $SessionDir 'voice.txt')
for ($index = 0; $index -lt $lines.Count; $index++) {
    $wave = Join-Path $SessionDir ($index.ToString() + '.wav')
    $voice.SetOutputToWaveFile($wave)
    $voice.Speak($lines[$index])
    $voice.SetOutputToNull()
}
$voice.Dispose()
""".lstrip(),
        encoding="utf-8-sig",
    )
    (scratch / "voice.txt").write_text("\n".join(scripts), encoding="utf-8")
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(power_shell), str(scratch)], check=True,
    )


def subtitle_time(seconds):
    whole, ms = divmod(round(seconds * 1000), 1000)
    minutes, sec = divmod(whole, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02d}:{minute:02d}:{sec:02d},{ms:03d}"


def main():
    (ROOT / "frames").mkdir(exist_ok=True)
    utterances = [line for chapter in LESSON for line in chapter[3]]
    with tempfile.TemporaryDirectory() as temp_name:
        scratch = Path(temp_name)
        make_speech([speech for _, speech in utterances], scratch)
        frames, pauses, sentences = [], [], []
        elapsed_samples = 0
        with wave.open(str(scratch / "audio.wav"), "wb") as audio:
            for index, (text, _) in enumerate(utterances):
                with wave.open(str(scratch / f"{index}.wav"), "rb") as line:
                    rate = line.getframerate()
                    if not index:
                        audio.setparams(line.getparams())
                    assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (
                        rate, line.getnchannels(), line.getsampwidth(),
                    )
                    start_sample = elapsed_samples
                    audio.writeframes(line.readframes(line.getnframes()))
                    elapsed_samples += line.getnframes()
                start = start_sample / rate
                end = elapsed_samples / rate
                sentences.append({"start": round(start, 3), "end": round(end, 3), "text": text})
                if index % 3 == 0:
                    section = index // 3
                    title, formula, lines, _ = LESSON[section]
                    path = f"frames/{section + 1:02d}.jpg"
                    draw_frame(section, title, formula, lines).save(ROOT / path, quality=94)
                    frames.append({"time": round(start, 3), "path": path,
                                   "ocr": "\n".join((title, formula, *lines))})
                gap = round(rate * (0.95 if index % 3 == 2 else 0.25))
                pauses.append(round((elapsed_samples + gap / 2) / rate, 3))
                audio.writeframes(bytes(gap * audio.getsampwidth() * audio.getnchannels()))
                elapsed_samples += gap
        duration = elapsed_samples / rate
        ends = [frame["time"] for frame in frames[1:]] + [duration]
        # The concat list uses only local ASCII paths, so apostrophes and non-ASCII
        # characters in the workspace location do not affect demuxer parsing.
        for frame in frames:
            target = scratch / Path(frame["path"]).name
            target.write_bytes((ROOT / frame["path"]).read_bytes())
        manifest = [
            f"file '{Path(frame['path']).name}'\nduration {end - frame['time']:.3f}"
            for frame, end in zip(frames, ends)
        ]
        manifest.append(f"file '{Path(frames[-1]['path']).name}'")
        (scratch / "slides.txt").write_text("\n".join(manifest) + "\n", encoding="ascii")
        subprocess.run(
            [get_ffmpeg_exe(), "-v", "error", "-y", "-f", "concat", "-safe", "1",
             "-i", str(scratch / "slides.txt"), "-i", str(scratch / "audio.wav"),
             "-vf", "fps=25,format=yuv420p", "-t", f"{duration:.3f}", "-c:v", "libx264",
             "-crf", "19", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
             str(ROOT / "video.mp4")], check=True,
        )

    (ROOT / "lesson.json").write_text(
        json.dumps({"duration": round(duration, 3), "sentences": sentences, "frames": frames,
                    "pauses": pauses, "warnings": []}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (ROOT / "subtitles.srt").write_text(
        "\n\n".join(
            f"{index}\n{subtitle_time(line['start'])} --> {subtitle_time(line['end'])}\n{line['text']}"
            for index, line in enumerate(sentences, 1)
        ) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
