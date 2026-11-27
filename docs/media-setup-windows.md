# Подключение FFmpeg и распознавания речи на Windows

Встроенный пример открывается сразу после установки приложения. Для своих видео на Windows 10/11 x64 установите FFmpeg. Если у вас уже есть субтитры SRT или VTT, этого достаточно.

Откройте PowerShell в распакованной папке Кадрописи и выполните команду.

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-media.ps1
~~~

Чтобы обрабатывать видео без субтитров, добавьте ключ `-Speech`. Эта команда устанавливает FFmpeg, whisper.cpp для процессора и многоязычную модель Whisper Base. Модель поддерживает русский язык.

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-media.ps1 -Speech
~~~

Интернет нужен во время установки. Загрузка FFmpeg занимает около 120 МБ, а комплект с моделью — около 280 МБ. Скрипт сверяет SHA‑256 каждого скачанного файла. Права администратора не нужны. Повторный запуск сохраняет уже установленные компоненты. После установки перезапустите приложение и выберите свой файл или [тестовый урок](../examples/demo/README.md). Распознавание выполняется локально.

Приложение автоматически находит установленные компоненты в папке `%LOCALAPPDATA%\VideoLessonTools`.

| Компонент | Путь внутри папки |
| --- | --- |
| FFmpeg 9.1 Essentials | `ffmpeg\bin\ffmpeg.exe` |
| FFprobe 9.1 | `ffmpeg\bin\ffprobe.exe` |
| whisper.cpp b5907 | `whisper.cpp\Release\whisper-cli.exe` |
| Whisper Base | `models\ggml-base.bin` |

Источники загрузки — [сборка FFmpeg для Windows, указанная на сайте FFmpeg](https://ffmpeg.org/download.html#build-windows), [архив FFmpeg 9.1 от Gyan](https://github.com/GyanD/codexffmpeg/releases/tag/9.1), [сборка whisper.cpp b5907](https://github.com/ggml-org/whisper.cpp/releases/tag/b5907) и [модель Whisper Base](https://huggingface.co/ggerganov/whisper.cpp/blob/fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-base.bin).

Распознавание текста на кадрах через Tesseract подключается отдельно по желанию. Кадры и экспорт доступны без него. Параметры подключения описаны в [технической документации](media.md#инструменты).
