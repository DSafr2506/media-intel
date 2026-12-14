// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { GoogleCalendar } from '../src/product/GoogleCalendar';
const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('../src/product/api', () => ({ request }));
beforeEach(() => {
  request.mockReset();
  request.mockImplementation((path: string) => path === 'me/google'
    ? Promise.resolve({ available: true, connected: false, mode: 'plan', target: 'primary', error: '' })
    : new Promise(() => {}));
});
afterEach(cleanup);
it('основной календарь подключается только с режимом Пойду', async () => {
  render(<GoogleCalendar />);
  const button = await screen.findByRole('button', { name: 'Подключить Google' });
  expect((screen.getByLabelText('Календарь Google') as HTMLSelectElement).value).toBe('primary');
  expect(screen.queryByLabelText('Что синхронизировать с Google')).toBeNull();
  fireEvent.click(button);
  await waitFor(() => expect(request).toHaveBeenCalledWith('me/google/connect', { mode: 'plan', target: 'primary' }));
});
it('переход с обзора на основной календарь сбрасывает режим на участие', async () => {
  render(<GoogleCalendar />);
  await screen.findByRole('button', { name: 'Подключить Google' });
  fireEvent.change(screen.getByLabelText('Календарь Google'), { target: { value: 'app' } });
  fireEvent.change(screen.getByLabelText('Что синхронизировать с Google'), { target: { value: 'overview' } });
  fireEvent.change(screen.getByLabelText('Календарь Google'), { target: { value: 'primary' } });
  fireEvent.click(screen.getByRole('button', { name: 'Подключить Google' }));
  await waitFor(() => expect(request).toHaveBeenCalledWith('me/google/connect', { mode: 'plan', target: 'primary' }));
});
