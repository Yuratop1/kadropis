"""Exercise the real browser UI with deterministic API responses.

Run with an existing Playwright environment: python tests/ui_playwright.py
Set PLAYWRIGHT_CHANNEL to use a different installed Chromium channel.
"""

import json
import os
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://lesson-ui.test"
WEB = Path(__file__).resolve().parents[1] / "web"
STATIC = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
VIDEO = {"name": "lesson.mp4", "mimeType": "video/mp4", "buffer": b"video fixture"}
CAPTIONS = {"name": "lesson.vtt", "mimeType": "text/vtt", "buffer": b"WEBVTT\n"}
NOTES = {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"lesson notes"}


def multipart_fields(request):
    content_type = request.headers["content-type"].encode("ascii")
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type + b"\r\n\r\n" + request.post_data_buffer
    )
    fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        fields[name] = (part.get_filename(), part.get_payload(decode=True))
    return fields


class LessonApi:
    status = "running"
    progress = 37
    message = "Тестовая фаза обработки"
    create_error = None
    export_error = None

    def __init__(self, page):
        self.created = []
        self.exported = []
        page.route(f"{ORIGIN}/**", self.handle)

    def handle(self, route):
        request = route.request
        path = request.url.removeprefix(ORIGIN)
        if path in STATIC and request.method == "GET":
            name, mime = STATIC[path]
            return route.fulfill(path=WEB / name, content_type=f"{mime}; charset=utf-8")
        if path == "/api/jobs" and request.method == "POST":
            self.created.append(multipart_fields(request))
            if self.create_error:
                return route.fulfill(status=422, json={"error": self.create_error})
            return route.fulfill(status=201, json={"id": "test-job"})
        if path == "/api/jobs/test-job" and request.method == "GET":
            fields = self.created[-1]
            return route.fulfill(json={
                "id": "test-job", "status": self.status, "progress": self.progress,
                "message": self.message, "mode": fields["mode"][1].decode(),
                "budget": int(fields["budget"][1]), "video_url": None,
                "sections": [{
                    "title": "Свет и цвет", "start": 3, "end": 12,
                    "bullets": ["Учитывайте направление света"],
                    "frame": {"url": "/test-frame.svg", "time": 5},
                    "extras": [{"text": "Дополнение о цвете", "source": "Учебник композиции"}],
                }] if self.status == "ready" else [],
                "warnings": ["Тестовое предупреждение"],
            })
        if path == "/test-frame.svg" and request.method == "GET":
            return route.fulfill(content_type="image/svg+xml", body=(
                '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="50"/>'
            ))
        if path == "/api/jobs/test-job/export" and request.method == "POST":
            payload = json.loads(request.post_data)
            self.exported.append(payload)
            if self.export_error:
                return route.fulfill(status=422, json={"error": self.export_error})
            return route.fulfill(headers={
                "content-type": "application/octet-stream",
                "content-disposition": f'attachment; filename="lesson.{payload["format"]}"',
            }, body=b"download fixture")
        return route.fulfill(status=404)


class LessonUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        missing = [name for name, _ in STATIC.values() if not (WEB / name).is_file()]
        if missing:
            raise FileNotFoundError(f"Missing UI files: {', '.join(missing)}")
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "msedge"))
        cls.addClassCleanup(cls.browser.close)

    def open_page(self, **context_options):
        context = self.browser.new_context(**context_options)
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(5_000)
        api = LessonApi(page)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(errors, []))
        page.goto(ORIGIN)
        expect(page.locator("#upload-screen")).to_be_visible()
        return page, api

    def open_editor(self, page, api):
        api.status = "ready"
        api.progress = 100
        page.locator("#demo-button").click()
        expect(page.locator("#editor-screen")).to_be_visible()

    def test_keyboard_demo_announces_server_progress_and_opens_editor(self):
        page, api = self.open_page()
        page.locator("#demo-button").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#progress-screen")).to_be_visible()
        expect(page.locator("#progress-title")).to_be_focused()
        expect(page.locator("#progress-bar")).to_have_js_property("value", 37)
        expect(page.locator("#progress-message")).to_have_text(api.message)
        api.progress = 74
        api.message = "Подготовка кадров"
        expect(page.locator("#progress-bar")).to_have_js_property("value", 74)
        expect(page.locator("#progress-message")).to_have_text(api.message)
        expect(page.locator("#progress-history li").filter(has_text=api.message)).to_have_count(1)
        api.status = "ready"
        api.progress = 100
        expect(page.locator("#editor-screen")).to_be_visible()
        expect(page.locator("#editor-title")).to_be_focused()
        self.assertEqual(api.created[0]["demo"], (None, b"1"))
        self.assertNotIn("video", api.created[0])
        sections = page.locator("#sections")
        expect(sections.get_by_text("Дополнение о цвете")).to_be_visible()
        expect(sections.get_by_text("Учебник композиции", exact=False)).to_be_visible()
        expect(sections.locator("img")).to_be_visible()
        expect(sections).to_contain_text("0:03")
        expect(page.get_by_text("Тестовое предупреждение")).to_be_visible()

    def test_progress_history_updates_the_frame_counter_in_one_row(self):
        page, api = self.open_page()
        api.message = "Кадры: 1/72"
        page.locator("#demo-button").click()
        history = page.locator("#progress-history li")
        expect(history).to_have_text(["Кадры: 1/72"])

        api.progress = 41
        api.message = "Кадры: 4/72"
        expect(page.locator("#progress-bar")).to_have_js_property("value", 41)
        expect(page.locator("#progress-value")).to_have_text("41%")
        expect(page.locator("#progress-message")).to_have_text("Кадры: 4/72")
        expect(history).to_have_text(["Кадры: 4/72"])

        api.progress = 80
        api.message = "Поиск границ тем и отбор тезисов"
        expect(page.locator("#progress-value")).to_have_text("80%")
        expect(history).to_have_text(["Кадры: 4/72", api.message])

    def test_budget_mode_changes_by_native_radio_and_visible_label(self):
        page, _ = self.open_page()
        page.locator("#upload-options summary").click()
        words = page.get_by_role("radio", name="Слова", exact=True)
        slides = page.get_by_role("radio", name="Слайды", exact=True)
        budget_label = page.locator("#budget-label")
        words.check()
        expect(words).to_be_checked()
        expect(budget_label).to_have_text("Максимум слов")

        page.get_by_text("Слайды", exact=True).click()
        expect(slides).to_be_checked()
        expect(budget_label).to_have_text("Максимум слайдов")
        page.get_by_text("Слова", exact=True).click()
        expect(words).to_be_checked()
        expect(budget_label).to_have_text("Максимум слов")

    def test_export_enforces_word_budget_and_submits_edits_in_each_format(self):
        page, api = self.open_page()
        page.locator("#upload-options summary").click()
        words = page.locator('[name="mode"][value="words"]')
        words.press("Space")
        expect(words).to_be_checked()
        self.open_editor(page, api)
        budget = int(api.created[0]["budget"][1])
        section = page.locator("#sections")
        title = section.locator('input[type="text"], input:not([type])').first
        bullet = section.locator("textarea").first
        title.fill("Направление света")
        bullet.fill("слово " * (budget + 1))
        expect(page.locator("#limit-status")).to_be_visible()
        for export in page.locator("[data-export]").all():
            expect(export).to_be_disabled()
        bullet.fill("Сравните тени")
        for fmt in ("html", "docx", "pptx"):
            button = page.locator(f'[data-export="{fmt}"]')
            expect(button).to_be_enabled()
            with page.expect_download() as result:
                button.click()
            self.assertEqual(result.value.suggested_filename, f"lesson.{fmt}")
            self.assertEqual(api.exported[-1], {"format": fmt, "sections": [
                {"title": "Направление света", "bullets": ["Сравните тени"]},
            ]})

    def test_export_server_error_preserves_edits_for_retry(self):
        page, api = self.open_page()
        self.open_editor(page, api)
        title = page.locator('#sections input[type="text"], #sections input:not([type])').first
        title.fill("Исправленный заголовок")
        api.export_error = "Невозможно подготовить документ"
        button = page.locator('[data-export="docx"]')
        button.click()
        expect(page.locator("#export-error")).to_contain_text(api.export_error)
        expect(title).to_have_value("Исправленный заголовок")
        api.export_error = None
        with page.expect_download():
            button.click()
        self.assertEqual(api.exported[-1]["sections"][0]["title"], "Исправленный заголовок")

    def test_processing_error_can_return_to_upload(self):
        page, api = self.open_page()
        api.status = "error"
        api.message = "Не удалось обработать урок"
        page.locator("#demo-button").click()
        expect(page.locator("#progress-message")).to_have_text(api.message)
        page.locator("#retry-button").click()
        expect(page.locator("#upload-screen")).to_be_visible()
        expect(page.locator("#demo-button")).to_be_enabled()

    def test_upload_passes_multipart_inputs_and_displays_server_error(self):
        page, api = self.open_page()
        api.create_error = "Выберите другой видеофайл"
        page.locator("#upload-options summary").click()
        for selector, upload in (("#video", VIDEO), ("#subtitles", CAPTIONS), ("#material", NOTES)):
            page.locator(selector).set_input_files(upload)
            expect(page.locator(f"{selector}-filename")).to_contain_text(upload["name"])
        page.locator("#budget-plus").click()
        budget = page.locator("#budget").input_value()
        language = page.locator("#language").input_value()
        page.locator("#start-button").click()
        expect(page.get_by_text(api.create_error, exact=True)).to_be_visible()
        self.assertEqual(api.created, [{
            "video": ("lesson.mp4", VIDEO["buffer"]),
            "subtitles": ("lesson.vtt", CAPTIONS["buffer"]),
            "material": ("notes.txt", NOTES["buffer"]),
            "language": (None, language.encode()),
            "mode": (None, b"slides"),
            "budget": (None, budget.encode()),
        }])

    def test_speech_setup_hint_and_default_upload_without_subtitles(self):
        page, api = self.open_page()
        hint = page.locator("#transcript-hint")
        options = page.locator("#upload-options")
        expect(options.locator("#language")).to_be_hidden()
        expect(hint).to_contain_text("Для видео без субтитров нужна разовая настройка распознавания")
        expect(hint).to_contain_text("Инструкция в «Справке»")
        page.get_by_role("button", name="Справка", exact=True).click()
        expect(page.get_by_role("dialog").locator("code")).to_have_text(r".\setup-media.cmd -Speech")
        page.keyboard.press("Escape")
        options.locator("summary").click()
        page.locator("#subtitles").set_input_files(CAPTIONS)
        expect(hint).to_contain_text("будут использованы субтитры")
        page.get_by_role("button", name="Убрать субтитры").click()
        expect(hint).to_contain_text("разовая настройка")
        options.locator("summary").click()
        page.locator("#video").set_input_files(VIDEO)
        page.get_by_role("button", name="Обработать видео").click()
        expect(page.locator("#progress-bar")).to_have_js_property("value", 37)
        self.assertEqual(api.created, [{
            "video": ("lesson.mp4", VIDEO["buffer"]),
            "language": (None, b"ru"),
            "mode": (None, b"slides"),
            "budget": (None, b"3"),
        }])

    def test_drag_drop_video_and_discard_it_without_sending_job(self):
        page, api = self.open_page()
        transfer = page.evaluate_handle("""() => {
            const transfer = new DataTransfer();
            transfer.items.add(new File(["video fixture"], "dropped.mp4", { type: "video/mp4" }));
            return transfer;
        }""")
        page.locator("#video-drop").dispatch_event("drop", {"dataTransfer": transfer})
        expect(page.locator("#video-filename")).to_contain_text("dropped.mp4")
        page.get_by_role("button", name="Убрать видео").click()
        expect(page.locator("#video-filename")).not_to_contain_text("dropped.mp4")
        page.locator("#start-button").click()
        expect(page.locator("#form-error")).to_be_visible()
        self.assertEqual(api.created, [])

    def test_mobile_width_and_keyboard_dialog(self):
        page, _ = self.open_page(viewport={"width": 320, "height": 720}, is_mobile=True,
                                 has_touch=True)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
        page.locator("#help-open").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#help-dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#help-dialog")).to_be_hidden()
        expect(page.locator("#help-open")).to_be_focused()


if __name__ == "__main__":
    unittest.main(verbosity=2)
