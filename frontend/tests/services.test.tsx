// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { LocalEvents } from '../src/ui/LocalEvents';
import { App } from '../src/ui/App';
import { store } from '../src/application/store';
import { initialState } from '../src/application/state';

const status = { configured: false, connected: false, username: '', error: '', subscribers: 0, allowedChats: 0, deliveries: {}, recent: [], schedule: { hour: 9, minute: 0 }, timezone: 'Europe/Moscow' };
beforeEach(() => {
  window.history.replaceState(null, '', '/');
  store.reset(initialState());
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    let body: unknown = { entries: [] };
    if (path.includes('telegram/status')) body = status;
    if (path.includes('weekly-plan')) body = { weekStart: '2027-05-10', weekEnd: '2027-05-16', eventCount: 3, deadlineCount: 1, text: 'ДЕМО · План недели с проверенными событиями' };
    return { ok: true, json: async () => body };
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('три части продукта', () => {
  it('ивенты по умолчанию в Москве; переключение города и очередь проверки', () => {
    render(<LocalEvents />);
    expect((screen.getByLabelText('Город') as HTMLSelectElement).value).toBe('moscow');
    expect(screen.queryByRole('button', { name: /Лекция: рекомендательные системы/ })).toBeNull();
    fireEvent.change(screen.getByLabelText('Город'), { target: { value: 'spb' } });
    fireEvent.click(screen.getByRole('button', { name: /Лекция: рекомендательные системы/ }));
    expect(screen.getByRole('heading', { name: 'Лекция: рекомендательные системы · демо' })).toBeDefined();
    expect(screen.queryByRole('link', { name: 'Регистрация' })).toBeNull();
    fireEvent.change(screen.getByLabelText('Город'), { target: { value: 'moscow' } });
    fireEvent.click(screen.getByRole('button', { name: /На проверке/ }));
    expect(screen.getByRole('button', { name: /Демодень: дата уточняется/ })).toBeDefined();
  });
  it('пустая реальная афиша не подменяется вымышленными событиями', () => {
    render(<LocalEvents />);
    fireEvent.click(screen.getByRole('button', { name: 'Реальная афиша' }));
    expect(screen.queryByRole('button', { name: /Митап: ИИ в продукте/ })).toBeNull();
    expect(screen.getByText('Сервер недоступен. Реальные события загрузить не удалось.')).toBeDefined();
  });
  it('Telegram показывает состояние подключения и предпросмотр без отправки', async () => {
    render(<App />);
    const nav = within(screen.getByRole('navigation'));
    expect(nav.getByRole('button', { name: 'Конференции' })).toBeDefined();
    expect(nav.getByRole('button', { name: 'Ивенты рядом' })).toBeDefined();
    fireEvent.click(nav.getByRole('button', { name: 'Telegram-план' }));
    await screen.findByText('Бот пока не подключён: токен не задан на сервере. Предпросмотр доступен.');
    fireEvent.click(screen.getByRole('button', { name: 'Сформировать план' }));
    expect(await screen.findByText('ДЕМО · План недели с проверенными событиями')).toBeDefined();
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls.some(([path]) => String(path).includes('/weekly-plan'))).toBe(true);
    expect(calls.some(([path]) => String(path).includes('sendMessage'))).toBe(false);
  });
});
