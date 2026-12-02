"""Run with Playwright: python tests/ui_draft_playwright.py."""

import os
import unittest

from playwright.sync_api import expect, sync_playwright
from ui_playwright import ORIGIN, LessonApi


class LessonDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "msedge"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.api = LessonApi(self.page)
        errors = []
        self.page.on("pageerror", lambda error: errors.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(errors, []))
        self.page.goto(ORIGIN)
        self.editor = self.page.locator("#editor-screen")
        self.upload = self.page.locator("#upload-screen")
        self.title = self.page.locator(".section-title").first
        self.bullets = self.page.locator(".section-bullets").first

    def open_editor(self):
        self.api.status = "ready"
        self.api.progress = 100
        self.page.locator("#demo-button").click()
        expect(self.editor).to_be_visible()

    def test_reload_resumes_processing_and_opens_the_same_job(self):
        self.page.locator("#demo-button").click()
        progress = self.page.locator("#progress-bar")
        expect(progress).to_have_js_property("value", 37)

        self.api.progress = 62
        self.page.reload()
        expect(progress).to_be_visible()
        expect(progress).to_have_js_property("value", 62)
        expect(self.page.locator("#progress-value")).to_have_text("62%")
        self.api.status = "ready"
        self.api.progress = 100
        expect(self.editor).to_be_visible()
        self.assertEqual(len(self.api.created), 1)

    def test_reload_preserves_raw_edits_and_export_uses_them(self):
        self.open_editor()
        self.title.fill("")
        self.bullets.fill("  Сравните тени  \n\n  Проверьте свет  \n")
        self.page.reload()
        expect(self.title).to_have_value("")
        expect(self.bullets).to_have_value("  Сравните тени  \n\n  Проверьте свет  \n")
        export = self.page.locator('[data-export="html"]')
        expect(export).to_be_disabled()

        self.title.fill("Свет и тени")
        self.page.reload()
        expect(self.title).to_have_value("Свет и тени")
        with self.page.expect_download():
            export.click()
        self.assertEqual(self.api.exported[-1]["sections"], [
            {"title": "Свет и тени", "bullets": ["Сравните тени", "Проверьте свет"]},
        ])

    def test_new_lesson_discards_the_previous_job(self):
        self.open_editor()
        self.title.fill("Старый заголовок")
        self.page.locator("#new-lesson").click()
        self.page.reload()
        expect(self.upload).to_be_visible()
        self.open_editor()
        expect(self.title).to_have_value("Свет и цвет")

    def test_shorter_and_longer_reuse_the_lesson_and_preserve_edited_drafts(self):
        self.open_editor()
        self.page.evaluate("renderEditor({...job, selection_revision: 1})")
        original = self.page.evaluate("job")
        calls = []

        def reselect(route):
            payload = route.request.post_data_json
            calls.append(payload)
            route.fulfill(json={**original, **payload, "selection_revision": len(calls) + 1})

        self.page.route(f"{ORIGIN}/api/jobs/test-job/reselect", reselect)
        self.page.locator("#reselect-panel summary").click()
        self.title.fill("Сохранённая правка")
        self.page.get_by_role("button", name="Подробнее", exact=True).click()
        self.page.get_by_role("button", name="Изменить объём", exact=True).click()
        expect(self.page.locator("#reselect-budget")).to_have_value("6")
        expect(self.title).to_have_value("Свет и цвет")
        self.page.get_by_role("button", name="Короче", exact=True).click()
        expect(self.page.locator("#reselect-budget")).to_have_value("1")
        expect(self.page.locator("#reselect-status")).to_have_text("Отбор обновлён.")
        self.page.locator("#reselect-budget").fill("3")
        self.page.get_by_role("button", name="Обновить отбор").click()
        expect(self.title).to_have_value("Сохранённая правка")
        self.assertEqual([p["budget"] for p in calls], [6, 1, 3])
        self.assertEqual(len(self.api.created), 1)

    def test_missing_job_returns_to_upload_and_clears_the_association(self):
        self.open_editor()
        missing = []

        def missing_job(route):
            missing.append(route.request.url)
            route.fulfill(status=404, json={"error": "Задача не найдена."})

        self.page.route(f"{ORIGIN}/api/jobs/test-job", missing_job)
        self.page.reload()
        expect(self.upload).to_be_visible()
        expect(self.page.locator("#form-error")).to_be_visible()
        self.page.reload()
        expect(self.upload).to_be_visible()
        expect(self.page.locator("#form-error")).to_be_hidden()
        self.assertEqual(len(missing), 1)

    def test_temporary_poll_failure_keeps_the_draft_for_next_reload(self):
        self.open_editor()
        self.title.fill("Сохранённый заголовок")
        url = f"{ORIGIN}/api/jobs/test-job"

        def unavailable(route):
            route.fulfill(status=503, json={"error": "Сервер временно недоступен."})

        self.page.route(url, unavailable)
        self.page.reload()
        expect(self.page.locator("#retry-button")).to_be_visible()
        self.page.unroute(url, unavailable)
        self.page.reload()
        expect(self.title).to_have_value("Сохранённый заголовок")
        self.assertEqual(len(self.api.created), 1)

    def test_drafts_use_both_mode_and_budget_when_rendering_the_same_job(self):
        self.open_editor()
        self.title.fill("Три слайда")

        def render_variant(mode, budget):
            self.page.evaluate("""([mode, budget]) => renderEditor({ ...job, mode, budget })""",
                               [mode, budget])

        render_variant("slides", 5)
        expect(self.title).to_have_value("Свет и цвет")
        self.title.fill("Пять слайдов")
        render_variant("words", 5)
        expect(self.title).to_have_value("Свет и цвет")
        self.title.fill("Пять слов")
        render_variant("slides", 5)
        expect(self.title).to_have_value("Пять слайдов")
        self.page.reload()
        expect(self.title).to_have_value("Три слайда")
        render_variant("words", 5)
        expect(self.title).to_have_value("Пять слов")


if __name__ == "__main__":
    unittest.main(verbosity=2)
