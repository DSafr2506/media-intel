"""Check the default Pages route or authenticated catalog without changing team data."""
import sys
from playwright.sync_api import sync_playwright, expect

url = sys.argv[1]
team = "--team" in sys.argv
with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome" if "--chrome" in sys.argv else None)
    page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ru-RU")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    if not team:
        page.on("request", lambda r: errors.append(r.url) if "/api/" in r.url else None)
    page.goto(url)
    if team:
        page.get_by_label("Email", exact=True).fill("browser@example.org")
        page.get_by_label("Пароль", exact=True).fill("browser-test-password-2026")
        page.get_by_role("button", name="Войти", exact=True).click()
    else:
        expect(page.get_by_text("Демо · Реестр", exact=False)).to_be_visible()
    cards = page.locator(".product-event")
    expect(cards.first).to_be_visible()
    count = cards.count()
    geo = page.get_by_role("combobox", name="География", exact=True)
    totals = {}
    for area in ("russia", "abroad", "unknown"):
        geo.select_option(area)
        totals[area] = cards.count()
        assert page.locator(f'.product-event[data-area="{area}"]').count() == cards.count()
    print("Catalog", count, totals, flush=True)
    assert sum(totals.values()) == count and min(totals["russia"], totals["abroad"]) > 0
    geo.select_option("abroad")
    for width in (320, 390, 1440):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    page.get_by_role("button", name="Календарь", exact=True).click()
    expect(page.locator('.product-calendar button[data-area="abroad"]').first).to_be_visible()
    page.get_by_role("button", name="Список", exact=True).click()
    page.set_viewport_size({"width": 390, "height": 844})
    cards.first.click()
    dialog = page.get_by_role("dialog")
    expect(dialog.locator('.geo-badge[data-area="abroad"]')).to_be_visible()
    if not team:
        dialog.get_by_role("button", name="Добавить в план", exact=True).click()
        page.get_by_role("navigation").get_by_text("Участие команды").click()
        expect(cards).to_have_count(1)
        expect(cards.first).to_have_attribute("data-area", "abroad")
    else:
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1440, "height": 900})
        page.get_by_role("button", name="Создать публикацию").click()
        dialog.get_by_role("combobox", name="Период", exact=True).select_option("year")
        for area, total in totals.items():
            dialog.get_by_role("combobox", name="География", exact=True).select_option(area)
            expect(dialog.locator(".publication-list input")).to_have_count(total, timeout=10000)
    assert not errors, errors
    browser.close()
    print("Geography smoke passed")
