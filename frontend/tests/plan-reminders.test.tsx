// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  PlanReminders,
  PlanReminderSettings,
} from "../src/product/PlanReminders";
import type { EventDecision, LiveEntry } from "../src/product/Product";
const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../src/product/api", () => ({ request }));
afterEach(cleanup);

const start = new Date(Date.now() + 3600000).toISOString();
const entry = {
  id: "a",
  title: "Конференция",
  start,
  status: "active",
} as LiveEntry;
const item = {
  id: "notice",
  eventId: "a",
  otherIds: ["b"],
  google: true,
  minutesBefore: 60,
  start,
};
const inbox = { minutesBefore: [60], items: [item] };
const refresh = vi.fn(async () => {});

it("показывает конфликты в напоминании, открывает карточку и откладывает", async () => {
  const open = vi.fn();
  render(
    <PlanReminders
      inbox={inbox}
      entries={[entry, { ...entry, id: "b", title: "Саммит" }]}
      open={open}
      refresh={refresh}
    />,
  );
  expect(screen.getByText(/Проверьте пересечение/).textContent).toContain(
    "Саммит, личный календарь Google",
  );
  fireEvent.click(screen.getByText("Конференция"));
  expect(open).toHaveBeenCalledWith(entry);
  fireEvent.click(screen.getByText("Отложить на 10 минут"));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith("me/plan-reminders/notice", {
      action: "snooze",
    }),
  );
});

it("не показывает старое время после переноса", () => {
  render(
    <PlanReminders
      inbox={inbox}
      entries={[{ ...entry, start: null }]}
      open={vi.fn()}
      refresh={refresh}
    />,
  );
  expect(screen.queryByText("Конференция")).toBeNull();
});

it("показывает предупреждение о спорной дате и скрывает уведомление старой версии", () => {
  const decision: EventDecision = {
    eventId: "a", eventVersion: "current", source: "public", status: "disputed",
    reason: "Организатор указал разные даты", calendar: "hold", reminder: "date_review",
  };
  const props = { entries: [{ ...entry, eventDecision: decision }], open: vi.fn(), refresh };
  const { rerender } = render(<PlanReminders {...props} inbox={{
    ...inbox, items: [{ ...item, google: false, otherIds: [], eventDecision: decision }],
  }} />);
  expect(screen.getByText(decision.reason)).toBeTruthy();
  expect(screen.queryByText("Скоро в моём плане")).toBeNull();
  rerender(<PlanReminders {...props} inbox={{
    ...inbox, items: [{ ...item, eventDecision: { ...decision, eventVersion: "previous" } }],
  }} />);
  expect(screen.queryByText(entry.title)).toBeNull();
});

it("отключает напоминания отдельно от сроков регистрации", async () => {
  render(<PlanReminderSettings inbox={inbox} refresh={refresh} />);
  fireEvent.click(screen.getByLabelText("За час"));
  fireEvent.click(screen.getByText("Сохранить сроки"));
  await screen.findByText("Напоминания выключены");
  expect(request).toHaveBeenCalledWith(
    "me/plan-reminders",
    { channels: [], minutesBefore: [] },
    "PUT",
  );
});

it("добавляет Telegram только после явного выбора", async () => {
  render(<PlanReminderSettings inbox={inbox} refresh={refresh} linked />);
  fireEvent.click(screen.getByLabelText(/Дублировать напоминания/));
  fireEvent.click(screen.getByText("Сохранить сроки"));
  await screen.findByText("Настройки сохранены");
  expect(request).toHaveBeenLastCalledWith(
    "me/plan-reminders",
    { channels: ["in_app", "telegram"], minutesBefore: [60] },
    "PUT",
  );
});
