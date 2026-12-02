"""Verify a running Kadropis release in Microsoft Edge and save sample exports."""

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

EXPECTED_BULLETS = (
    "График линейной функции — прямая.",
    "Число b показывает, где прямая пересекает ось y.",
    "Для построения прямой достаточно двух точек.",
)


class HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments = []

    def handle_data(self, data):
        self.fragments.append(data)


def verify_document(path, fmt):
    if fmt == "html":
        reader = HtmlText()
        reader.feed(path.read_text(encoding="utf-8"))
        content = " ".join(reader.fragments)
    else:
        with ZipFile(path) as archive:
            assert archive.testzip() is None, f"Повреждён файл {path}"
            if fmt == "pptx":
                parts = [name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
                assert len(parts) == 3, f"В презентации {len(parts)} слайдов вместо 3"
            else:
                parts = ["word/document.xml"]
            content = " ".join(
                " ".join(node.itertext())
                for name in parts
                for node in ElementTree.fromstring(archive.read(name)).iter()
                if node.tag.rsplit("}", 1)[-1] == "t"
            )
    content = " ".join(content.split())
    for bullet in EXPECTED_BULLETS:
        assert bullet in content, f"В {path.name} пропущен тезис: {bullet}"


def verify_ready(page):
    expect(page.locator("#editor-screen")).to_be_visible(timeout=180_000)
    expect(page.locator("#progress-bar")).to_have_js_property("value", 100)
    expect(page.locator("#progress-value")).to_have_text("100%")
    expect(page.locator("#sections .section-card").first).to_be_visible()
    expect(page.locator("#lesson-video")).to_be_visible()


def reselect(page, mode, limit):
    settings = page.locator("#reselect-panel")
    if settings.get_attribute("open") is None:
        settings.locator("summary").click()
    page.locator("#reselect-mode").select_option(mode)
    page.locator("#reselect-budget").fill(str(limit))
    page.get_by_role("button", name="Обновить отбор").click()
    page.get_by_role("button", name="Изменить объём", exact=True).click()
    expect(page.locator("#reselect-status")).to_have_text("Отбор обновлён.")
    expect(page.locator("#reselect-mode")).to_have_value(mode)
    expect(page.locator("#reselect-budget")).to_have_value(str(limit))


def exercise_demo(page, output):
    page.get_by_role("button", name="Открыть пример").click()
    verify_ready(page)
    expect(page.locator("#sections .section-card")).to_have_count(3)
    titles = page.locator(".section-title")
    original_title = titles.first.input_value()
    edited_title = f"{original_title} графика"
    titles.first.fill(edited_title)
    page.reload()
    expect(titles.first).to_have_value(edited_title)

    second_card = page.locator(".section-card").nth(1)
    expect(second_card.locator(".source-variables-overview")).to_be_visible()
    second_card.get_by_text("Исходные тезисы", exact=True).click()
    source = second_card.get_by_role("listitem").filter(has_text=EXPECTED_BULLETS[1])
    page.wait_for_function("document.querySelector('#lesson-video').readyState >= 1")
    source.get_by_role("button", name="Перейти к", exact=False).press("Enter")
    page.wait_for_function("""() => {
      const video = document.querySelector('#lesson-video');
      return !video.seeking && video.currentTime > 18 && video.currentTime < 22;
    }""")
    expect(page.locator("#lesson-video")).to_be_focused()

    reselect(page, "words", 125)
    expect(page.locator(".section-card").first.get_by_role("heading", name="Раздел 1")).to_be_visible()
    expect(titles.first).not_to_have_value(edited_title)
    # A distinct edit in the words variant exercises its confirmation and draft restoration.
    titles.first.fill(f"{titles.first.input_value()} функции")
    reselect(page, "slides", 3)
    expect(titles.first).to_have_value(edited_title)
    titles.first.fill(original_title)
    page.get_by_role("link", name="К скачиванию").click()
    expect(page.locator("#export-panel")).to_be_focused()
    print("Готовность 100%, правка после перезагрузки, переход к таймкоду и отбор 3 → 125 → 3 проверены.")

    for fmt in ("pptx", "docx", "html"):
        with page.expect_download() as download:
            page.locator(f'[data-export="{fmt}"]').click()
        target = output / f"kadropis-demo.{fmt}"
        download.value.save_as(target)
        verify_document(target, fmt)
        print(f"Скачан и проверен {target}")


def exercise_upload(page, project):
    page.locator("#new-lesson").click()
    options = page.locator("#upload-options")
    expect(options.locator("#language")).to_be_hidden()
    expect(page.locator("#transcript-hint")).to_contain_text("Инструкция в «Справке».")
    options.locator("summary").click()
    expect(options.locator("#language")).to_be_visible()
    page.locator("#budget-plus").click()
    expect(page.locator("#upload-preset")).to_have_text("Русский · до 4 слайдов")
    page.locator("#budget-minus").click()
    demo = project / "examples" / "demo"
    for input_id, filename in (("video", "video.mp4"), ("subtitles", "subtitles.srt"), ("material", "material.txt")):
        page.locator(f"#{input_id}").set_input_files(demo / filename)
        expect(page.locator(f"#{input_id}-filename")).to_contain_text(filename)
    expect(page.locator("#transcript-hint")).to_have_text("Для расшифровки будут использованы субтитры.")
    page.locator("#start-button").click()
    verify_ready(page)
    count = page.locator("#sections .section-card").count()
    assert 1 <= count <= 3, f"После загрузки получено {count} слайдов при лимите 3"
    bullets = "\n".join(field.input_value() for field in page.locator(".section-bullets").all())
    assert EXPECTED_BULLETS[0] in bullets, f"После загрузки пропущен тезис: {EXPECTED_BULLETS[0]}"
    expect(page.locator("#sections .extra-source").first).to_contain_text("material.txt")
    print("Ручная загрузка MP4, SRT и TXT дошла до 100%. Тезисы и ссылка на заметки отображаются.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="URL работающего редактора")
    parser.add_argument("project", type=Path, help="Папка распакованного проекта")
    parser.add_argument("output", type=Path, help="Папка для проверенных файлов экспорта")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            page.set_default_timeout(20_000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(args.url, wait_until="networkidle")
            expect(page.locator("#upload-screen")).to_be_visible()
            exercise_demo(page, args.output)
            exercise_upload(page, args.project)
            assert not errors, "\n".join(errors)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
