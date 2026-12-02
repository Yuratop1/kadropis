"""Run with Playwright against a running local studio: python tests/browser_bullet_sources.py URL."""

import sys

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
    page.goto(sys.argv[1], wait_until="networkidle")
    with page.expect_response(
        lambda response: (
            response.request.method == "GET"
            and "/api/jobs/" in response.url
            and "/asset/" not in response.url
            and response.ok
            and response.json()["status"] == "ready"
        ),
    ) as pending:
        page.get_by_role("button", name="Открыть пример").click()
    sections = pending.value.json()["sections"]
    expect(page.locator("#editor-screen")).to_be_visible()
    assert page.locator("#progress-bar").evaluate("bar => bar.value") == 100
    page.wait_for_function("document.querySelector('video').readyState >= 2")
    checked_seek = False
    checked_symbols = False
    for index, section in enumerate(sections):
        card = page.locator(".section-card").nth(index)
        sources = card.locator(".section-bullet-sources")
        summary = sources.locator("summary")
        overview = summary.locator(".source-variables-overview")
        symbols = list(dict.fromkeys(symbol for source in section["bullet_sources"] for symbol in source.get("variables", [])))
        if symbols:
            expect(overview).to_have_text(", ".join(symbols))
            expect(overview).to_be_visible()
        else:
            expect(overview).to_have_count(0)
        summary.focus(timeout=3000)
        summary.press("Enter")
        items = sources.get_by_role("listitem")
        expect(items).to_have_count(len(section["bullets"]))
        card.get_by_role("textbox", name="Тезисы, каждый на новой строке").fill(
            "Отредактированный тезис"
        )
        for item_index, original in enumerate(section["bullets"]):
            item = items.nth(item_index)
            expect(item.get_by_text(original, exact=True)).to_be_visible()
            source = section["bullet_sources"][item_index]
            annotation = item.locator(".source-variables")
            if source.get("variables"):
                expect(annotation).to_be_visible()
                expect(annotation.locator("code")).to_have_text(", ".join(source["variables"]))
                checked_symbols = True
            else:
                expect(annotation).to_have_count(0)
            start = source["start"]
            if not checked_seek and start > 0:
                seek = item.get_by_role("button", name="Перейти к", exact=False)
                expect(seek).to_have_accessible_description(original)
                seek.focus()
                seek.press("Enter")
                page.wait_for_function(
                    "start => Math.abs(document.querySelector('video').currentTime - start) < 0.1",
                    arg=start,
                )
                expect(page.locator("video")).to_be_focused()
                checked_seek = True
    assert checked_seek
    assert checked_symbols
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    browser.close()
    print("Original bullet sources and keyboard seek verified on the demo video.")
