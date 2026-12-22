"""Touch and offline checks against the isolated team service."""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.evaluate(
        """Array.from(document.querySelectorAll('body *')).filter(
            e => e.getBoundingClientRect().right > innerWidth
        ).slice(0, 10).map(e => [e.tagName, e.className, e.clientWidth])"""
    )
    for dialog in page.locator("dialog[open]").all():
        assert dialog.evaluate("d => d.scrollWidth <= d.clientWidth"), dialog.get_attribute("class")


def check(context, device, url):
    page = context.new_page()
    page.set_default_timeout(15000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    assert page.locator("html").get_attribute("data-environment") == "test"
    page.evaluate("""() => new Promise((resolve, reject) => {
        if (navigator.serviceWorker.controller) return resolve(true);
        navigator.serviceWorker.addEventListener("controllerchange", () => resolve(true), { once: true });
        setTimeout(() => reject(Error("Service worker not active")), 15000);
    })""")
    manifest = context.request.get(url + "manifest.webmanifest")
    assert manifest.ok and manifest.json()["display"] == "standalone"
    cdp = context.new_cdp_session(page)
    cdp.send("Page.enable")
    assert cdp.send("Page.getAppManifest")["errors"] == []
    issues = cdp.send("Page.getInstallabilityErrors")["installabilityErrors"]
    assert not issues, issues
    print(device, "PWA installability passed", flush=True)
    fits(page)
    page.get_by_label("Email", exact=True).fill("browser@example.org")
    page.get_by_label("Пароль", exact=True).fill("browser-test-password-2026")
    page.get_by_role("button", name="Войти", exact=True).tap()
    nav = page.get_by_role("navigation")
    modal = page.get_by_role("dialog")
    expect(nav).to_be_visible()
    fits(page)
    nav.get_by_text("Ивенты").tap()
    expect(page.locator(".product-event").first).to_contain_text("ТЕСТ · Встреча по ИИ")
    page.get_by_role("searchbox").fill("Встреча")
    page.get_by_role("button", name="Фильтры").tap()
    expect(modal).to_be_visible()
    modal.get_by_role("combobox", name="География", exact=True).select_option("abroad")
    expect(modal.get_by_text("Показать · 0")).to_be_visible()
    modal.get_by_text("Сбросить").tap()
    fits(page)
    modal.get_by_text("Показать · 1").tap()
    page.get_by_text("Календарь", exact=True).tap()
    event = page.locator(".product-calendar-day button").first
    expect(event).to_be_visible()
    fits(page)
    page.get_by_text("Следующий месяц").tap()
    expect(page.locator(".empty-month")).to_be_visible()
    page.get_by_text("Предыдущий месяц").tap()
    event.tap()
    fits(page)
    modal.get_by_label("Заметка", exact=True).fill("Личная заметка " + device)
    # The desktop smoke check may already have added this event to the shared test account.
    save = modal.get_by_role("button", name="Добавить в план", exact=True)
    if not save.count():
        save = modal.get_by_role("button", name="Сохранить заметку", exact=True)
    save.tap()
    expect(modal).to_have_count(0)
    nav.get_by_text("Участие команды").tap()
    page.get_by_role("button", name="Моё", exact=True).tap()
    page.locator(".product-event").first.tap()
    expect(modal.get_by_label("Заметка", exact=True)).to_have_value("Личная заметка " + device)
    modal.get_by_text("Закрыть", exact=True).tap()
    nav.get_by_text("Повестка").tap()
    expect(page.locator(".deadline-panel")).to_be_visible()
    fits(page)
    page.get_by_text("Создать публикацию", exact=True).tap()
    modal.get_by_role("combobox", name="Раздел", exact=True).select_option("local")
    modal.get_by_role("combobox", name="Период", exact=True).select_option("year")
    modal.get_by_text("Сформировать сообщение", exact=True).tap()
    expect(modal.locator("textarea.overview-message").first).to_be_visible()
    assert "Личная заметка" not in modal.locator("textarea.overview-message").first.input_value()
    fits(page)
    modal.get_by_text("Закрыть", exact=True).tap()
    nav.get_by_text("Настройки").tap()
    expect(page.get_by_role("heading", name="Настройки", exact=True)).to_be_visible()
    fits(page)
    nav.get_by_text("Конференции").tap()
    page.get_by_role("button", name="Загрузить мероприятия").tap()
    book = Path(__file__).resolve().parents[2] / "data/conferences-2027-source.xlsx"
    def upload(name, data):
        return {"name": name, "mimeType": "application/octet-stream", "buffer": data}

    modal.get_by_label("Документ с мероприятиями").set_input_files([
        upload(book.name, book.read_bytes()),
        upload("Ивенты.csv", "Название;Год\nBatch test forum;2027".encode()),
        upload("Повтор.xlsx", book.read_bytes()),
        upload("Ошибка.pdf", b"broken file"),
    ])
    expect(modal.get_by_text("Обработано 4 из 4")).to_be_visible(timeout=30000)
    expect(modal.get_by_text("Все строки · 214")).to_be_visible(timeout=30000)
    expect(modal.locator(".batch-file .error")).to_have_count(1)
    expect(modal.get_by_text("Повтор", exact=True)).to_be_visible()
    expect(modal.locator(".import-rows")).to_contain_text("Batch test forum")
    fits(page)
    modal.get_by_text("Выбрать другие документы").tap()
    modal.get_by_label("Документ с мероприятиями").set_input_files(book)
    expect(modal.get_by_text("Все строки · 213")).to_be_visible(timeout=30000)
    fits(page)
    modal.get_by_text("Закрыть", exact=True).tap()
    page.set_viewport_size({"width": 320, "height": 640})
    fits(page)
    cached = page.evaluate("""async () => {
      const keys = await caches.keys();
      return (await Promise.all(keys.map(async k => (await (await caches.open(k)).keys())
        .map(r => new URL(r.url).pathname)))).flat();
    }""")
    assert "/offline.html" in cached and all(
        p.startswith("/assets/") or p in ("/offline.html", "/offline.css", "/icon-192.png",
                                           "/icon-512.png", "/apple-touch-icon.png") for p in cached
    ), cached
    context.set_offline(True)
    expect(page.locator(".offline-banner")).to_be_visible()
    page.reload()
    expect(page.get_by_text("Нет соединения", exact=True)).to_be_visible()
    context.set_offline(False)
    page.get_by_text("Повторить подключение").tap()
    page.get_by_text("Выйти", exact=True).tap()
    expect(page.get_by_role("button", name="Войти", exact=True)).to_be_visible()
    assert not errors, errors
    print(device, "mobile checks passed", flush=True)


with sync_playwright() as pw:
    for name in ("iPhone 13", "Pixel 5"):
        with pw.chromium.launch_persistent_context(
            "", channel="chrome" if "--chrome" in sys.argv else None,
            locale="ru-RU", **{k: v for k, v in pw.devices[name].items() if k != "default_browser_type"},
        ) as profile:
            check(profile, name, sys.argv[1])
