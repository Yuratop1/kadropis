# Подключение FFmpeg и распознавания речи на Windows

Встроенный пример открывается сразу после установки приложения. Для своих видео на Windows 10/11 x64 установите FFmpeg. Если у вас уже есть субтитры SRT или VTT, этого достаточно.

Откройте PowerShell в распакованной папке Кадрописи и выполните команду.

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-media.ps1
~~~

Чтобы обрабатывать видео без субтитров, добавьте ключ `-Speech`. Команда устанавливает FFmpeg, whisper.cpp для процессора и многоязычную модель Whisper Base. Для уточнения обозначений в русскоязычных математических репликах она также устанавливает Vosk Small RU 0.22. Если загрузка Vosk прервалась, можно продолжить работу с Whisper и позднее повторить установку.

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-media.ps1 -Speech
~~~

Интернет нужен во время установки. Загрузка FFmpeg занимает около 120 МБ, а комплект с моделями — около 325 МБ. Скрипт сверяет SHA‑256 каждого скачанного файла. Права администратора не нужны. Повторный запуск сохраняет уже установленные компоненты. После установки перезапустите приложение и выберите свой файл или [тестовый урок](../examples/demo/README.md). Распознавание выполняется локально.

Приложение автоматически находит установленные компоненты в папке `%LOCALAPPDATA%\VideoLessonTools`.

| Компонент | Путь внутри папки |
| --- | --- |
| FFmpeg 9.1 Essentials | `ffmpeg\bin\ffmpeg.exe` |
| FFprobe 9.1 | `ffmpeg\bin\ffprobe.exe` |
| whisper.cpp b5907 | `whisper.cpp\Release\whisper-cli.exe` |
| Whisper Base | `models\ggml-base.bin` |
| Vosk Small RU 0.22 | `models\vosk-model-small-ru-0.22\` |

Переменная окружения `KADROPIS_VOSK_MODEL` позволяет указать путь к распакованной модели Vosk. Значение `off` отключает уточнение. При наличии SRT или VTT приложение использует текст субтитров.

Если сайт Vosk недоступен, установщик пробует зеркало на GitHub. Если обе загрузки сорвались, сохраните архив с исходным именем в папку `%LOCALAPPDATA%\VideoLessonTools\downloads` и повторите команду с `-Speech`. Скрипт проверяет SHA‑256 независимо от источника. [Официальный архив](https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip) · [Зеркало на GitHub](https://github.com/BartekReterski/VoskModels/releases/tag/v1)

Источники загрузки — [сборка FFmpeg для Windows, указанная на сайте FFmpeg](https://ffmpeg.org/download.html#build-windows), [архив FFmpeg 9.1 от Gyan](https://github.com/GyanD/codexffmpeg/releases/tag/9.1), [сборка whisper.cpp b5907](https://github.com/ggml-org/whisper.cpp/releases/tag/b5907), [модель Whisper Base](https://huggingface.co/ggerganov/whisper.cpp/blob/fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-base.bin) и [модели Vosk](https://alphacephei.com/vosk/models).

Распознавание текста на кадрах через Tesseract подключается отдельно по желанию. Кадры и экспорт доступны без него. Параметры подключения описаны в [технической документации](media.md#инструменты).
