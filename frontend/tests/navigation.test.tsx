// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../src/ui/App';
import { store } from '../src/application/store';
import { initialState } from '../src/application/state';

beforeEach(() => { store.reset(initialState()); window.history.replaceState(null, '', '/'); vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {}))); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('новый путь пользователя', () => {
  it('нет разделов отслеживания и людей; темы доступны в настройках', () => {
    render(<App />);
    const nav = within(screen.getByRole('navigation'));
    expect(nav.queryByRole('button', { name: /Слежу|Люди/ })).toBeNull();
    fireEvent.click(nav.getByRole('button', { name: 'Сбор и интеграции' }));
    const main = within(screen.getByRole('main'));
    expect(main.queryByRole('spinbutton')).toBeNull();
    fireEvent.click(main.getByRole('button', { name: 'ИИ' }));
    expect(store.get().state.profile.interests).toContain('ai');
    expect(main.getByRole('button', { name: 'ИИ' }).getAttribute('aria-pressed')).toBe('true');
  });
  it('календарь показывает события без решения об участии и открывает карточку', () => {
    render(<App />);
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: 'Календарь конференций' }));
    const main = within(screen.getByRole('main'));
    fireEvent.click(main.getByRole('button', { name: /^27 мая 2027, мероприятий:/ }));
    fireEvent.click(main.getByRole('button', { name: /^Практикум по прикладному ИИ · демо/ }));
    expect(within(screen.getByRole('complementary')).getByRole('heading', { name: 'Практикум по прикладному ИИ · демо' })).toBeDefined();
    expect(store.get().state.decisions).toHaveLength(0);
    expect(main.getByText('Календарь компьютера пока не подключён.')).toBeDefined();
  });
  it('неизвестная дата доступна отдельным списком, задачи отдельной вкладкой', () => {
    render(<App />);
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: 'Календарь конференций' }));
    const main = within(screen.getByRole('main'));
    fireEvent.click(main.getByRole('button', { name: /^Дата уточняется/ }));
    expect(main.getByRole('button', { name: /^Форум КВАНТ 2027/ })).toBeDefined();
    fireEvent.click(main.getByRole('button', { name: /^Задачи$/ }));
    expect(main.getByLabelText('Новая задача')).toBeDefined();
  });
});
