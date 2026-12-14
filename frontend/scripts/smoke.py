"""Браузерный прогон маршрута показа: python3 scripts/smoke.py [url] [папка для скриншотов].
Нужен запущенный `npm run preview` (по умолчанию http://127.0.0.1:4173)."""
import sys
import re
from playwright.sync_api import sync_playwright, expect

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:4173/"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else "/tmp/smoke"
errors, external = [], []


def shot(page, name):
    import os
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=False)


def step(msg):
    print(f"✓ {msg}")


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ru-RU")
    page.on("console", lambda m: errors.append(m.text) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: external.append(r.url) if not r.url.startswith(URL.rstrip("/")) and not r.url.startswith("data:") else None)
    page.goto(URL + "?scenario=legacy")
    page.evaluate("localStorage.clear()")
    page.reload()
    main = page.get_by_role("main")
    insp = page.get_by_role("complementary")

    # День 1
    expect(page.get_by_text("День 1 из 7")).to_be_visible()
    shot(page, "01-today")
    page.get_by_role("navigation").get_by_role("button", name="Сбор и интеграции").click()
    main.get_by_role("button", name="ИИ", exact=True).click()
    main.get_by_role("button", name="Партнёрства", exact=True).click()
    expect(page.get_by_role("navigation").get_by_role("button", name="Слежу за…")).to_have_count(0)
    expect(main.get_by_role("spinbutton")).to_have_count(0)
    step("темы и цели, без отслеживания людей")

    page.get_by_role("navigation").get_by_role("button", name="Конференции").click()
    expect(main.get_by_text("Снимок реестра: 186 записей")).to_be_visible()
    main.get_by_role("searchbox").fill("КВАНТ")
    main.get_by_role("button", name="Форум КВАНТ 2027").first.click()
    expect(insp.get_by_text("Реестр · строка 8")).to_be_visible()
    expect(insp.get_by_text("Точная дата не указана")).to_be_visible()
    shot(page, "02-kvant")
    main.get_by_role("searchbox").fill("нет такого события")
    expect(main.get_by_text("Ничего не найдено")).to_be_visible()
    main.get_by_role("button", name="Сбросить фильтры").click()
    step("реестр: КВАНТ строка 8, пустой поиск и сброс фильтров")

    page.get_by_role("navigation").get_by_role("button", name=re.compile(r"^Календарь конференций")).click()
    main.get_by_role("button", name="27 мая 2027, мероприятий:", exact=False).click()
    expect(main.get_by_role("button", name="Практикум по прикладному ИИ · демо", exact=False)).to_be_visible()
    shot(page, "03-calendar-auto")
    step("мероприятие в календаре без решения об участии")

    page.get_by_role("navigation").get_by_role("button", name="Ивенты рядом").click()
    expect(main.get_by_label("Город")).to_have_value("moscow")
    main.get_by_label("Город").select_option("spb")
    main.get_by_role("button", name="Лекция: рекомендательные системы").click()
    expect(main.get_by_text("Санкт-Петербург · Санкт-Петербург, демонстрационная площадка", exact=True)).to_be_visible()
    shot(page, "03b-spb")
    page.get_by_role("navigation").get_by_role("button", name="Telegram-план").click()
    main.get_by_role("button", name="Сформировать план").click()
    expect(main.get_by_role("region", name="Предпросмотр Telegram")).to_be_visible()
    expect(main.locator("pre")).to_contain_text("ДЕМО")
    shot(page, "03c-telegram")
    step("проверенные ивенты Петербурга и предпросмотр Telegram без отправки")

    # День 2
    page.get_by_role("button", name="Следующий день").click()
    expect(page.get_by_text("День 2 из 7")).to_be_visible()
    page.get_by_role("navigation").get_by_role("button", name="Уведомления").click()
    expect(main.get_by_text("Новое мероприятие: «Форум прикладного ИИ · демо»")).to_have_count(1)
    main.get_by_text("Новое мероприятие: «Форум прикладного ИИ · демо»").click()
    insp.get_by_role("button", name="Критично", exact=True).click()
    insp.get_by_role("button", name="Закрепить").click()
    insp.get_by_label("Текст заметки").fill("Уточнить окно для встречи")
    insp.get_by_label("Для команды").check()
    expect(insp.get_by_text("Локальная демонстрация, доступ другим пользователям не подключён.")).to_be_visible()
    insp.get_by_role("button", name="Сохранить заметку").click()
    insp.get_by_role("button", name="Планирую", exact=True).click()
    expect(insp.get_by_text("Срочность — Регистрация до 13.05 — через 2 дн.")).to_be_visible()
    shot(page, "04-card-A")
    step("вторник: одно уведомление, пометка, закрепление, заметка, план")

    # День 3
    page.get_by_role("button", name="Следующий день").click()
    page.get_by_role("button", name="Помощник").click()
    insp.get_by_role("button", name="Предложить задачу").click()
    insp.get_by_role("button", name="Подтвердить и создать").click()
    expect(insp.get_by_text("Новых задач предложить нечего.")).to_be_visible()
    step("среда: задача регистрации по подтверждению")

    # День 4
    page.get_by_role("button", name="Следующий день").click()
    page.get_by_role("navigation").get_by_role("button", name="Сегодня").click()
    main.get_by_role("button", name="Форум прикладного ИИ · демо").first.click()
    expect(insp.get_by_text("Стало: 14:00–15:00")).to_be_visible()
    expect(insp.get_by_text("Обновлено: форум начнётся в 14:00").first).to_be_visible()
    expect(insp.get_by_label("Текст заметки")).to_have_value("Уточнить окно для встречи")
    shot(page, "05-diff")
    page.get_by_role("navigation").get_by_role("button", name=re.compile(r"^Календарь конференций")).click()
    expect(main.get_by_text("Пересечение участия.", exact=False).first).to_be_visible()
    shot(page, "06-conflict")
    main.get_by_role("button", name="Перенести демо-встречу на 16:00").click()
    main.get_by_role("button", name="Да, перенести").click()
    expect(main.get_by_text("16:00–17:00")).to_be_visible()
    step("четверг: diff, конфликт, перенос встречи с подтверждением")

    # День 5
    page.get_by_role("button", name="Следующий день").click()
    page.get_by_role("navigation").get_by_role("button", name="Сегодня").click()
    main.get_by_role("button", name="Форум прикладного ИИ · демо").first.click()
    expect(insp.get_by_text("Противоречие").first).to_be_visible()
    expect(insp.get_by_text("Источник сейчас недоступен. Показано последнее известное значение.")).to_be_visible()
    insp.get_by_role("button", name="Повторить сценарную проверку").click()
    expect(insp.get_by_text("Источник снова доступен", exact=False)).to_be_visible()
    page.get_by_role("button", name="Помощник").click()
    insp.get_by_role("button", name="Что важно?").click()
    expect(insp.get_by_text("Помощник временно недоступен", exact=False)).to_be_visible()
    page.get_by_role("navigation").get_by_role("button", name=re.compile(r"^Календарь конференций")).click()
    main.get_by_role("button", name="Задачи", exact=True).click()
    main.get_by_role("button", name="Завершить").click()
    expect(main.get_by_text("Закрытые")).to_be_visible()
    shot(page, "07-friday")
    step("пятница: спор, восстановление источника, сбой помощника, задача закрыта")

    # Перезагрузка на дне 5
    page.reload()
    expect(page.get_by_text("День 5 из 7")).to_be_visible()
    page.get_by_role("navigation").get_by_role("button", name="Сегодня").click()
    main.get_by_role("button", name="Форум прикладного ИИ · демо").first.click()
    expect(insp.get_by_label("Текст заметки")).to_have_value("Уточнить окно для встречи")
    expect(insp.get_by_role("button", name="Критично", exact=True)).to_have_attribute("aria-pressed", "true")
    step("перезагрузка: день, заметка и пометка восстановлены")

    # День 6
    page.get_by_role("button", name="Следующий день").click()
    page.get_by_role("navigation").get_by_role("button", name="Сегодня").click()
    important = main.get_by_role("region", name="Важно")
    first = important.locator(".item-title").first
    expect(first).to_have_text("Форум прикладного ИИ · демо")
    important.get_by_role("button", name="Форум прикладного ИИ · демо").click()
    insp.get_by_role("button", name="Открепить").click()
    insp.get_by_role("button", name="Снять пометку").click()
    shot(page, "08-saturday")
    step("суббота: ручная важность, снятие пометки без весов людей")

    # День 7
    page.get_by_role("button", name="Следующий день").click()
    main.get_by_role("button", name="Форум прикладного ИИ · демо").first.click()
    insp.get_by_role("button", name="Подготовить черновик").click()
    draft = insp.locator(".draft")
    expect(draft).to_contain_text("Организатор: АО Демо Лаб")
    assert "14:00" not in draft.inner_text() and "Уточнить окно" not in draft.inner_text()
    shot(page, "09-draft")
    page.get_by_role("navigation").get_by_role("button", name="Итоги недели").click()
    expect(main.get_by_text("Форум прикладного ИИ · демо: Планирую")).to_be_visible()
    assert "Уточнить окно" not in main.inner_text()
    shot(page, "10-digest")
    expect(page.get_by_role("button", name="Неделя завершена")).to_be_disabled()
    step("воскресенье: черновик без спорного времени и заметок, итоги")

    page.get_by_role("button", name="Сбросить демо").click()
    page.get_by_role("button", name="Сбросить к первому дню").click()
    expect(page.get_by_text("День 1 из 7")).to_be_visible()
    step("сброс к первому дню")

    # Узкий экран: карточка — слой с закрытием и возвратом фокуса
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("navigation").get_by_role("button", name="Конференции").click()
    btn = main.get_by_role("button", name="Форум КВАНТ 2027").first
    btn.click()
    expect(insp.get_by_role("heading", name="Форум КВАНТ 2027")).to_be_focused()
    page.keyboard.press("Escape")
    expect(btn).to_be_focused()
    shot(page, "11-mobile")
    step("узкий экран: слой карточки, Escape возвращает фокус")

    browser.close()

print("Ошибки и предупреждения консоли:", errors or "нет")
print("Внешние запросы:", external or "нет")
if errors or external:
    sys.exit(1)
