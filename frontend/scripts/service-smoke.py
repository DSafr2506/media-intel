"""End-to-end team-service checks, with an isolated seeded SERVICE_ENV=test API."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

url=sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:8001/'
shots=Path(sys.argv[2] if len(sys.argv)>2 else '/tmp/media-intel-product-shots')
shots.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
    options={'executable_path':sys.argv[3]} if len(sys.argv)>3 else {}
    browser=p.chromium.launch(**options)
    page=browser.new_page(viewport={'width':1440,'height':1000},locale='ru-RU')
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.goto(url)
    page.get_by_label('Email',exact=True).fill('browser@example.org')
    page.get_by_label('Пароль',exact=True).fill('browser-test-password-2026')
    page.get_by_role('button',name='Войти',exact=True).click()
    expect(page.get_by_role('heading',name='Конференции',exact=True)).to_be_visible()
    page.get_by_role('navigation').get_by_role('button',name='Ивенты',exact=True).click()
    page.get_by_role('button',name='ТЕСТ · Встреча по ИИ',exact=False).click()
    dialog=page.get_by_role('dialog')
    dialog.get_by_label('Решение',exact=True).select_option('going')
    dialog.get_by_label('Заметка',exact=True).fill('PRIVATE BROWSER NOTE')
    dialog.get_by_role('button',name='Сохранить',exact=True).click()
    expect(dialog).to_have_count(0)
    page.get_by_role('navigation').get_by_role('button',name='Мой план',exact=True).click()
    expect(page.get_by_role('button',name='ТЕСТ · Встреча по ИИ',exact=False)).to_be_visible()
    page.screenshot(path=str(shots/'plan.png'))
    page.reload()
    page.get_by_role('navigation').get_by_role('button',name='Мой план',exact=True).click()
    page.get_by_role('button',name='ТЕСТ · Встреча по ИИ',exact=False).click()
    expect(page.get_by_label('Заметка',exact=True)).to_have_value('PRIVATE BROWSER NOTE')
    page.keyboard.press('Escape')
    page.get_by_role('navigation').get_by_role('button',name='Настройки',exact=True).click()
    expect(page.get_by_role('heading',name='Google Calendar',exact=True)).to_be_visible()
    expect(page.get_by_text('Подключение появится после настройки Google администратором.',exact=False)).to_be_visible()
    page.get_by_role('button',name='Создать или заменить ссылку').click()
    link=page.get_by_label('Персональная ссылка').input_value()
    response=page.request.get(link)
    assert response.status==200
    assert 'BEGIN:VCALENDAR' in response.text() and 'PRIVATE BROWSER NOTE' not in response.text()
    page.screenshot(path=str(shots/'settings.png'))
    page.get_by_role('navigation').get_by_role('button',name='Обзор',exact=True).click()
    expect(page.get_by_role('heading',name='Обзор мероприятий',exact=True)).to_be_visible()
    expect(page.get_by_role('button',name='ТЕСТ · Встреча по ИИ',exact=True)).to_be_visible()
    template=page.get_by_role('textbox',name='Сообщение 1 из 1').input_value()
    assert 'ТЕСТ · Встреча по ИИ' in template and 'PRIVATE BROWSER NOTE' not in template
    page.get_by_role('button',name='Создать ссылку обзора',exact=True).click()
    overview_link=page.get_by_label('Ссылка календаря обзора').input_value()
    overview_response=page.request.get(overview_link)
    assert overview_response.status==200 and 'TRANSP:TRANSPARENT' in overview_response.text()
    assert page.request.get(link).status==200
    page.screenshot(path=str(shots/'overview.png'))
    page.set_viewport_size({'width':390,'height':844})
    page.get_by_role('navigation').get_by_role('button',name='Ивенты',exact=True).click()
    page.get_by_role('button',name='ТЕСТ · Встреча по ИИ',exact=False).click()
    expect(page.get_by_role('dialog')).to_be_visible()
    page.screenshot(path=str(shots/'mobile.png'))
    page.keyboard.press('Escape')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.get_by_role('button',name='Выйти',exact=True).click()
    expect(page.get_by_role('button',name='Войти',exact=True)).to_be_visible()
    assert not errors,errors
    browser.close()
print('Team service browser checks passed: login, shared storage, calendar, mobile, logout.')
