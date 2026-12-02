import json
import socket
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from zipfile import ZipFile

from app import Handler, StudioServer, main
from studio import Jobs, add_explanations, word_count
from uploads import multipart


def form(fields):
    parts = []
    for name, value in fields.items():
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if isinstance(value, tuple):
            filename, value = value
            disposition += f'; filename="{filename}"'
        if isinstance(value, str):
            value = value.encode()
        parts.extend([b"--lesson", disposition.encode(), b"", value])
    return b"\r\n".join(parts + [b"--lesson--", b""])


MIME = "multipart/form-data; boundary=lesson"


@contextmanager
def server():
    with TemporaryDirectory() as root, StudioServer(("127.0.0.1", 0), Handler) as http:
        http.jobs = Jobs(root)
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield http, f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join()
            http.jobs.pool.shutdown()


class IntegrationTests(unittest.TestCase):
    def test_confirmed_speech_symbols_reach_the_editor_on_every_reselection(self):
        lesson = {"duration": 8, "transcript_source": "whisper", "sentences": [
            {"start": 0, "end": 8, "text": "Переменная x определяет наклон прямой.",
             "speech_variables": ["x", "b"]},
        ]}
        with TemporaryDirectory() as root:
            jobs = Jobs(root)
            self.addCleanup(jobs.pool.shutdown)
            for mode, budget in (("slides", 1), ("words", 50)):
                section, = jobs._select("lesson", (lesson, "", ""), mode, budget)["sections"]
                source, = section["bullet_sources"]
                self.assertEqual(source["variables"], ["x", "b"])
                self.assertEqual(source["text"], lesson["sentences"][0]["text"])
                self.assertNotIn("speech_variables", source)
            self.assertEqual(lesson["sentences"][0]["speech_variables"], ["x", "b"])
            lesson["transcript_source"] = "subtitles"
            section, = jobs._select("lesson", (lesson, "", ""), "slides", 1)["sections"]
            self.assertEqual(section["bullet_sources"][0]["variables"], ["x"])

    def test_startup_binds_a_free_port_if_the_default_is_occupied(self):
        with socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            used_port = occupied.getsockname()[1]
            stdout = StringIO()
            with (
                patch("app.DEFAULT_PORT", used_port),
                patch("sys.argv", ["app.py", "--open-browser"]),
                patch("app.webbrowser.open", return_value=True) as browser,
                patch.object(StudioServer, "serve_forever", autospec=True) as serve,
                redirect_stdout(stdout),
            ):
                main()
                started = serve.call_args.args[0]
                self.assertNotEqual(started.server_port, used_port)
                url = f"http://127.0.0.1:{started.server_port}"
                self.assertEqual(stdout.getvalue().strip(), url)
                browser.assert_called_once_with(url)

            with (
                patch("sys.argv", ["app.py", "--port", str(used_port), "--open-browser"]),
                patch("app.webbrowser.open") as browser,
                redirect_stderr(StringIO()) as stderr,
                self.assertRaises(SystemExit) as raised,
            ):
                main()
            self.assertEqual(raised.exception.code, 1)
            self.assertIn(f"Порт {used_port} уже занят", stderr.getvalue())
            browser.assert_not_called()

    def test_reselect_reuses_one_extraction_and_exports_the_current_selection(self):
        from studio import BASE

        demo = BASE / "examples" / "demo"
        lesson = json.loads((demo / "lesson.json").read_text(encoding="utf-8-sig"))

        def prepare(video, root, language, subtitles=None, progress=None):
            for frame in lesson["frames"]:
                target = root / frame["path"]
                target.parent.mkdir(exist_ok=True)
                target.write_bytes((demo / frame["path"]).read_bytes())
            return lesson

        def post(url, value):
            return urllib.request.urlopen(urllib.request.Request(
                url, json.dumps(value).encode(), {"Content-Type": "application/json"},
            ))

        with server() as (http, base), patch("media_pipeline.extract", side_effect=prepare) as extract:
            body = form({
                "video": ("lesson.mp4", b"sample"), "mode": "slides", "budget": "6",
                "material": ("notes.txt", (demo / "material.txt").read_bytes()),
            })
            with urllib.request.urlopen(urllib.request.Request(
                base + "/api/jobs", body, {"Content-Type": MIME},
            )) as response:
                url = f'{base}/api/jobs/{json.load(response)["id"]}'
            http.jobs.pool.submit(lambda: None).result(timeout=30)
            with urllib.request.urlopen(url) as response:
                first = json.load(response)
            self.assertEqual(first["status"], "ready", first)
            self.assertEqual(first.get("selection_revision"), 1)
            self.assert_variable_sources(first)

            with post(url + "/reselect", {"mode": "words", "budget": 350, "selection_revision": 1}) as response:
                selected = json.load(response)
            self.assertEqual((selected["mode"], selected["budget"], selected["selection_revision"]),
                             ("words", 350, 2))
            self.assertEqual(selected["video_url"], first["video_url"])
            self.assert_variable_sources(selected)
            self.assertTrue(any(s["extras"] for s in selected["sections"]))
            frame = next(s["frame"] for s in selected["sections"] if s["frame"])
            with urllib.request.urlopen(base + frame["url"]) as response:
                self.assertTrue(response.read().startswith(b"\xff\xd8"))

            # The same request can be replayed after a lost response, while a different stale request cannot overwrite it.
            with post(url + "/reselect", {"mode": "words", "budget": 350, "selection_revision": 1}) as response:
                self.assertEqual(json.load(response), selected)
            for budget, revision in ((1, 2), (0, 2), (True, 2), (351, 1)):
                with self.subTest(budget=budget, revision=revision):
                    with self.assertRaises(urllib.error.HTTPError) as failure:
                        post(url + "/reselect", {"mode": "words", "budget": budget, "selection_revision": revision})
                    self.assertEqual(failure.exception.code, 400)
                    failure.exception.close()
            with patch("selection.select", side_effect=RuntimeError("reselection failure")):
                with self.assertLogs("app", level="ERROR"), self.assertRaises(urllib.error.HTTPError) as failure:
                    post(url + "/reselect", {"mode": "slides", "budget": 1, "selection_revision": 2})
                self.assertEqual(failure.exception.code, 500)
                failure.exception.close()
            with urllib.request.urlopen(url) as response:
                self.assertEqual(json.load(response), selected)

            edits = [{"title": "Ручной заголовок", "bullets": ["Ручной тезис."]} for _ in selected["sections"]]
            payload = {"format": "html", "sections": edits, "selection_revision": 1}
            with self.assertRaises(urllib.error.HTTPError) as failure:
                post(url + "/export", payload)
            self.assertEqual(failure.exception.code, 400)
            failure.exception.close()
            payload["selection_revision"] = 2
            with post(url + "/export", payload) as response:
                article = response.read()
                self.assertIn("Ручной тезис.".encode(), article)
                self.assertNotIn("Переменные в реплике".encode(), article)
            with urllib.request.urlopen(url) as response:
                self.assertEqual(json.load(response), selected)
            edits[0]["title"] = "слово " * 351
            with self.assertRaises(urllib.error.HTTPError) as failure:
                post(url + "/export", payload)
            self.assertEqual(failure.exception.code, 400)
            failure.exception.close()
            extract.assert_called_once()

    def assert_variable_sources(self, state):
        marked = False
        for section in state["sections"]:
            sources = section["bullet_sources"]
            self.assertEqual([source["text"] for source in sources], section["bullets"])
            for source in sources:
                if source["text"] == "При x = 0 получаем y = b.":
                    self.assertEqual(source["variables"], ["x", "y", "b"])
                    marked = True
        self.assertTrue(marked)

    def test_initial_empty_selection_is_editable_and_can_be_retried(self):
        with server() as (http, base):
            body = form({"demo": "1", "mode": "words", "budget": "1"})
            with urllib.request.urlopen(urllib.request.Request(
                base + "/api/jobs", body, {"Content-Type": MIME},
            )) as response:
                url = f'{base}/api/jobs/{json.load(response)["id"]}'
            http.jobs.pool.submit(lambda: None).result(timeout=30)
            with urllib.request.urlopen(url) as response:
                first = json.load(response)
            self.assertEqual((first["status"], first["sections"]), ("ready", []))
            self.assertTrue(first["warnings"])
            payload = {"format": "html", "sections": [], "selection_revision": first["selection_revision"]}
            with self.assertRaises(urllib.error.HTTPError) as failure:
                urllib.request.urlopen(urllib.request.Request(
                    url + "/export", json.dumps(payload).encode(), {"Content-Type": "application/json"},
                ))
            self.assertEqual(failure.exception.code, 400)
            failure.exception.close()
            payload = {"mode": "slides", "budget": 3, "selection_revision": first["selection_revision"]}
            with urllib.request.urlopen(urllib.request.Request(
                url + "/reselect", json.dumps(payload).encode(), {"Content-Type": "application/json"},
            )) as response:
                self.assertTrue(json.load(response)["sections"])

    def test_upload_byte_exact(self):
        data = bytes(range(256)) + b"\r\n--lessonXYZ\r\n"
        body = form({"video": ("урок.mp4", data), "mode": "words"})
        with TemporaryDirectory() as tmp, multipart(BytesIO(body), MIME, len(body)) as fields:
            out = Path(tmp) / "out"
            fields["video"].save(out)
            self.assertEqual(fields["video"].filename, "урок.mp4")
            self.assertEqual(out.read_bytes(), data)
            self.assertEqual(fields["mode"].text(), "words")
        with self.assertRaises(ValueError), multipart(BytesIO(body[:-20]), MIME, len(body)) as _:
            pass

    def test_failed_processing_removes_temporary_input(self):
        from media_pipeline import MediaError

        with server() as (http, base), patch("media_pipeline.extract", side_effect=MediaError("Неверное видео.")):
            body = form({"video": ("incomplete.mp4", b"incomplete video")})
            request = urllib.request.Request(base + "/api/jobs", body, {"Content-Type": MIME})
            with self.assertLogs("studio", level="ERROR"):
                with urllib.request.urlopen(request) as response:
                    job = json.load(response)["id"]
                http.jobs.pool.submit(lambda: None).result(timeout=30)
            with urllib.request.urlopen(f"{base}/api/jobs/{job}") as response:
                state = json.load(response)
            self.assertEqual((state["status"], state["message"]), ("error", "Неверное видео."))
            self.assertFalse((http.jobs.storage / job).exists())

    def test_references_and_budget(self):
        sections = [{"title": "График функции", "bullets": ["График функции строят по точкам."], "extras": []}]
        material = "График функции\nhttps://example.org/lesson\nГрафик функции состоит из точек."
        add_explanations(sections, material, "урок.txt", allowance=3)
        self.assertEqual(sections[0]["extras"], [])
        add_explanations(sections, material, "урок.txt", allowance=5)
        self.assertEqual(sections[0]["extras"][0]["source"], "https://example.org/lesson")
        self.assertEqual(word_count(sections), 7)

    def test_demo_notes_explain_each_distinct_topic(self):
        from selection import select
        from studio import BASE

        root = BASE / "examples" / "demo"
        lesson = json.loads((root / "lesson.json").read_text(encoding="utf-8-sig"))
        sections = select(lesson, "slides", 3)["sections"]
        for section in sections:
            section["extras"] = []
        add_explanations(sections, (root / "material.txt").read_text(encoding="utf-8-sig"), "material.txt")
        sources = [s["extras"][0]["source"] for s in sections]
        self.assertEqual(sources, [f"material.txt, строка {n}" for n in (3, 5, 7)])

    def test_demo_to_edited_exports(self):
        with server() as (http, base):
            body = form({"demo": "1", "mode": "words", "budget": "140"})
            create = urllib.request.Request(base + "/api/jobs", body, {"Content-Type": MIME})
            with urllib.request.urlopen(create) as response:
                job = json.load(response)["id"]
            http.jobs.pool.submit(lambda: None).result(timeout=30)
            url = f"{base}/api/jobs/{job}"
            with urllib.request.urlopen(url) as response:
                state = json.load(response)
            self.assertEqual(state["status"], "ready", state["message"])
            self.assertEqual(state["progress"], 100)
            sections = state["sections"]
            self.assertTrue(sections)
            frame = next(s["frame"] for s in sections if s["frame"])
            with urllib.request.urlopen(base + frame["url"]) as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertTrue(response.read().startswith(b"\xff\xd8"))
            part = urllib.request.Request(base + state["video_url"], headers={"Range": "bytes=0-31"})
            with urllib.request.urlopen(part) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(len(response.read()), 32)
            edits = [{"title": "Правка", "bullets": ["Сохранённый тезис."]} for _ in sections]
            for fmt in ("pptx", "html", "docx"):
                payload = json.dumps({"format": fmt, "sections": edits}).encode()
                req = urllib.request.Request(url + "/export", payload, {"Content-Type": "application/json"})
                with urllib.request.urlopen(req) as response:
                    content = response.read()
                if fmt == "html":
                    self.assertIn("Сохранённый тезис.".encode(), content)
                else:
                    with ZipFile(BytesIO(content)) as doc:
                        self.assertIsNone(doc.testzip())
                        self.assertTrue(any("Сохранённый тезис.".encode() in doc.read(n)
                                            for n in doc.namelist() if n.endswith(".xml")))
            edits[0]["title"] = "слово " * 141
            payload = json.dumps({"format": "docx", "sections": edits}).encode()
            req = urllib.request.Request(url + "/export", payload, {"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as failure:
                urllib.request.urlopen(req)
            self.assertEqual(failure.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
