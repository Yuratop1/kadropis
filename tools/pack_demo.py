"""Package the original lesson and the exports verified by tests/release_smoke.py."""

import argparse
import hashlib
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo"
NAME = "Kadropis-demo"
INSTRUCTIONS = """Кадропись. Тестовый урок «График линейной функции»

1. Распакуйте архив и запустите Кадропись. Для ручной загрузки видео нужен FFmpeg.
2. В поле «Видео занятия» выберите video.mp4, раскройте «Субтитры, заметки и настройки».
   В поле «Субтитры» выберите subtitles.srt,
   в поле «Заметки к уроку» — material.txt. Длина видео — около минуты.
   Приложенные субтитры позволяют пройти тест без модели распознавания речи.
3. Выберите «Слайды» и укажите предел 3. Нажмите «Обработать видео».
   При ручной обработке короткого урока может получиться одна карточка.
4. Проверьте кадр, тезисы и источник пояснения. Измените заголовок, скачайте
   PPTX, DOCX или HTML и проверьте, что заголовок изменился в выгрузке.

Файлы в папке results получены кнопкой «Открыть пример» в Кадрописи.
Встроенный пример использует готовую разметку из папки examples/demo внутри
комплекта приложения. При пределе 3 он показывает три темы с кадрами.
При ручной загрузке редактор вычисляет границы тем заново, поэтому число
карточек и текст выгрузки могут отличаться.

Сценарий, иллюстрации и памятка созданы для Кадрописи.
Русская озвучка синтезирована голосом Microsoft Irina Desktop.
"""


def build(exports: Path, destination: Path) -> Path:
    files = {name: DEMO / name for name in ("video.mp4", "subtitles.srt", "material.txt")}
    for extension in ("pptx", "docx", "html"):
        filename = f"kadropis-demo.{extension}"
        files[f"results/{filename}"] = exports / filename
    for path in files.values():
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty demo file: {path}")

    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"{NAME}.zip"
    with tempfile.TemporaryDirectory(dir=destination) as scratch:
        staged = Path(scratch) / archive.name
        entries = {name: path.read_bytes() for name, path in files.items()}
        entries["Как пользоваться.txt"] = INSTRUCTIONS.replace("\n", "\r\n").encode("utf-8-sig")
        with ZipFile(staged, "w") as result:
            for name, contents in entries.items():
                entry = ZipInfo(f"{NAME}/{name}", date_time=(2026, 11, 28, 0, 0, 0))
                result.writestr(entry, contents, compress_type=ZIP_DEFLATED, compresslevel=6)
        with ZipFile(staged) as result:
            if bad := result.testzip():
                raise ValueError(f"Damaged archive member: {bad}")
        checksum = hashlib.sha256(staged.read_bytes()).hexdigest()
        staged.replace(archive)
    archive.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {archive.name}\n".encode("ascii"))
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", type=Path, help="Directory populated by tests/release_smoke.py")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    print(build(args.exports, args.out))
