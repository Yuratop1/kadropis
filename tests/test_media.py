import subprocess
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

from media_pipeline import MediaError, _ffmpeg, extract


class MediaInputTests(unittest.TestCase):
    def test_missing_video_reports_input_path(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "missing.mp4"
            with self.assertRaisesRegex(FileNotFoundError, "missing[.]mp4"):
                extract(video, Path(folder) / "output", "ru")


class MediaExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            ffmpeg = _ffmpeg()
        except MediaError as error:
            raise unittest.SkipTest(str(error)) from error
        cls.ffmpeg = ffmpeg

        folder = tempfile.TemporaryDirectory(prefix="video-lesson-tests-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.video = cls.folder / "Учебный пример.mp4"
        generation = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=black:s=320x240:r=12:d=4",
             "-f", "lavfi", "-i", "color=white:s=320x240:r=12:d=2",
             "-f", "lavfi", "-i", "color=black:s=320x240:r=12:d=2",
             "-f", "lavfi", "-i",
             "aevalsrc=exprs='if(between(t,2,5),0,0.2*sin(2*PI*440*t))':s=16000:d=8",
             "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[video]",
             "-map", "[video]", "-map", "3:a", "-c:v", "mpeg4", "-c:a", "aac",
             str(cls.video)],
            capture_output=True, check=False, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if generation.returncode:
            raise RuntimeError(f"Could not generate the video fixture: {generation.stderr}")
        cls.video_without_audio = cls.folder / "video without sound.mp4"
        subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(cls.video),
             "-map", "0:v:0", "-c:v", "copy", str(cls.video_without_audio)],
            check=True, timeout=30,
        )

    def test_audio_only_marks_whisper_source_and_keeps_subtitle_cues_empty(self):
        transcript = [{"start": 0.25, "end": 1.75, "text": "A term is defined."}]
        with patch("media_pipeline.transcribe", return_value=transcript):
            result = extract(self.video, self.folder / "asr-result", "en")
        self.assertEqual(result["sentences"], transcript)
        self.assertEqual(result["cues"], [])
        self.assertEqual(result["transcript_source"], "whisper")

    def test_extract_with_srt_returns_timed_transcript_and_deduplicated_frames(self):
        subtitles = self.folder / "субтитры.srt"
        subtitles.write_text(
            "1\n00:00:00,250 --> 00:00:01,750\nПример определяет термин.\n\n"
            "2\n00:00:05,500 --> 00:00:07,250\nЗатем решаем задачу.\n",
            encoding="utf-8-sig",
        )
        out = self.folder / "извлечённые кадры"
        progress = []
        result = extract(self.video, out, "ru", subtitles, lambda pct, msg: progress.append((pct, msg)))

        self.assertEqual(set(result), {"duration", "sentences", "cues", "transcript_source", "frames", "pauses", "warnings"})
        self.assertEqual(result["transcript_source"], "subtitles")
        self.assertAlmostEqual(result["duration"], 8, delta=0.15)
        self.assertEqual(result["sentences"], [
            {"start": 0.25, "end": 1.75, "text": "Пример определяет термин."},
            {"start": 5.5, "end": 7.25, "text": "Затем решаем задачу."},
        ])
        self.assertEqual(result["cues"], result["sentences"])
        self.assertEqual(len(result["pauses"]), 1)
        self.assertAlmostEqual(result["pauses"][0], 3.5, delta=0.15)

        frames = result["frames"]
        self.assertEqual(len(frames), 2)
        self.assertTrue(0 <= frames[0]["time"] < 1, frames)
        self.assertAlmostEqual(frames[1]["time"], 4, delta=0.75)
        brightness = []
        for frame in frames:
            with self.subTest(frame=frame):
                path = Path(frame["path"])
                self.assertFalse(path.is_absolute())
                self.assertTrue((out / path).resolve().is_relative_to(out.resolve()))
                self.assertGreater((out / path).stat().st_size, 0)
                self.assertIsInstance(frame["ocr"], str)
                pixel = subprocess.run(
                    [self.ffmpeg, "-nostdin", "-v", "error", "-i", str(out / path),
                     "-vf", "scale=1:1", "-pix_fmt", "gray", "-c:v", "rawvideo",
                     "-threads", "1", "-f", "rawvideo", "pipe:1"],
                    capture_output=True, check=True, timeout=15,
                ).stdout
                self.assertEqual(len(pixel), 1)
                brightness.append(pixel[0])
        self.assertLess(brightness[0], 30)
        self.assertGreater(brightness[1], 225)

        percents = [percent for percent, _ in progress]
        self.assertTrue(percents)
        self.assertEqual(percents, sorted(percents))
        self.assertGreaterEqual(percents[0], 0)
        self.assertEqual(percents[-1], 100)
        self.assertTrue(all(isinstance(message, str) and message for _, message in progress))
        self.assertIsInstance(result["warnings"], list)
        self.assertTrue(all(isinstance(warning, str) for warning in result["warnings"]))

    def test_demo_detects_slide_changes_with_the_same_background(self):
        demo = Path(__file__).resolve().parents[1] / "examples" / "demo"
        video = demo / "video.mp4"
        subtitles = demo / "subtitles.srt"
        if not (video.is_file() and subtitles.is_file()):
            self.skipTest("The demo video and subtitles are needed for the slide regression")

        result = extract(video, self.folder / "same template output", "ru", subtitles)
        frames = result["frames"]
        self.assertEqual(len(frames), 3, frames)
        for frame, change in zip(frames, (0, 19.49, 40.10), strict=True):
            self.assertAlmostEqual(frame["time"], change, delta=1.5)

    def test_webvtt_supports_cue_ids_settings_and_minute_timestamps(self):
        subtitles = self.folder / "captions.vtt"
        subtitles.write_text(
            "WEBVTT\n\nNOTE explanatory metadata\nIgnored.\n\n"
            "first\n00:00.500 --> 00:01.750 align:start\nKey example.\n\n"
            "next\n00:05.500 --> 00:06.500\nNext step.\n",
            encoding="utf-8",
        )
        result = extract(self.video, self.folder / "vtt output", "en", subtitles)
        self.assertEqual(result["sentences"], [
            {"start": 0.5, "end": 1.75, "text": "Key example."},
            {"start": 5.5, "end": 6.5, "text": "Next step."},
        ])

    def test_reconstructs_one_sentence_from_adjacent_webvtt_cues(self):
        subtitles = self.folder / "split sentence.vtt"
        subtitles.write_text(
            "WEBVTT\n\n"
            "00:00.250 --> 00:01.000\nI want to show you a different way\n\n"
            "00:01.000 --> 00:01.750\nto solve this equation.\n",
            encoding="utf-8",
        )
        result = extract(self.video, self.folder / "merged sentence output", "en", subtitles)
        self.assertEqual(result["sentences"], [{
            "start": 0.25, "end": 1.75,
            "text": "I want to show you a different way to solve this equation.",
        }])

    def test_long_pause_separates_unpunctuated_cues(self):
        subtitles = self.folder / "paused speech.vtt"
        subtitles.write_text(
            "WEBVTT\n\n"
            "00:00.250 --> 00:01.750\nthis is the first method\n\n"
            "00:05.500 --> 00:07.250\nnow try another method\n",
            encoding="utf-8",
        )
        result = extract(self.video, self.folder / "paused speech output", "en", subtitles)
        self.assertEqual(result["sentences"], [
            {"start": 0.25, "end": 1.75, "text": "this is the first method"},
            {"start": 5.5, "end": 7.25, "text": "now try another method"},
        ])

    def test_long_unpunctuated_run_produces_multiple_timed_units(self):
        video = self.folder / "long slide.mp4"
        subprocess.run(
            [self.ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
             "color=black:s=96x54:r=2:d=54", "-c:v", "mpeg4", str(video)],
            check=True, timeout=30,
        )
        texts = [f"now consider example number {index}" for index in range(26)]
        cues = [f"00:{2 * index:02d}.000 --> 00:{2 * index + 2:02d}.000\n{text}"
                for index, text in enumerate(texts)]
        subtitles = self.folder / "continuous speech.vtt"
        subtitles.write_text("WEBVTT\n\n" + "\n\n".join(cues), encoding="utf-8")

        result = extract(video, self.folder / "continuous speech output", "en", subtitles)
        sentences = result["sentences"]
        self.assertGreater(len(sentences), 1)
        self.assertLess(len(sentences), len(cues))
        self.assertEqual(" ".join(sentence["text"] for sentence in sentences), " ".join(texts))
        self.assertEqual(sentences[0]["start"], 0)
        self.assertEqual(sentences[-1]["end"], 52)
        for sentence in sentences:
            self.assertLess(sentence["start"], sentence["end"])
        for first, second in pairwise(sentences):
            self.assertAlmostEqual(first["end"], second["start"])

    def test_corrupt_video_reports_a_media_error(self):
        corrupt = self.folder / "corrupt.mp4"
        corrupt.write_text("This file has no media streams.", encoding="utf-8")
        out = self.folder / "broken output"
        with self.assertRaises(MediaError):
            extract(corrupt, out, "en")
        self.assertFalse((out / "frames").exists())

    def test_video_only_requires_subtitles(self):
        with self.assertRaisesRegex(MediaError, "SRT/VTT"):
            extract(self.video_without_audio, self.folder / "no transcript output", "en")

    def test_video_only_with_subtitles_preserves_text_and_reports_missing_audio(self):
        subtitles = self.folder / "video-only.srt"
        subtitles.write_text("1\n00:00:00,500 --> 00:00:02,000\nKey example.\n", encoding="utf-8")
        result = extract(self.video_without_audio, self.folder / "video-only output", "en", subtitles)
        self.assertEqual(result["sentences"], [{"start": 0.5, "end": 2.0, "text": "Key example."}])
        self.assertEqual(result["pauses"], [])
        self.assertTrue(any("Аудиодорожка" in warning for warning in result["warnings"]))
        self.assertTrue(result["frames"])

    def test_subtitles_entirely_outside_video_report_invalid_transcript(self):
        subtitles = self.folder / "out-of-range.srt"
        subtitles.write_text("1\n00:00:09,000 --> 00:00:10,000\nOutside the lesson.\n", encoding="utf-8")
        out = self.folder / "invalid transcript output"
        with self.assertRaisesRegex(MediaError, "SRT/VTT"):
            extract(self.video, out, "en", subtitles)
        self.assertFalse((out / "frames").exists())


if __name__ == "__main__":
    unittest.main()
