// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { DeadlineBadge, DeadlinePanel, remaining, urgency } from "../src/product/Deadlines";
import type { LiveEntry, State } from "../src/product/Product";

afterEach(cleanup);
const entry = { id: "a", title: "Тест", evidence: {}, status: "active", verificationStatus: "verified",
  deadline: {days: 7, sort: 1, closed: false, precise: false, label: "12.03.2027"} } as LiveEntry;
const state = { plans: [{ event_id: "a", decision: "saved" }], reminderDays: [7] } as State;

it("различает интервалы и последний день", () => {
  expect([0,1,3,4,7,8,14,15].map(urgency)).toEqual(["urgent","urgent","urgent","soon","soon","near","near","later"]);
  expect(remaining(0)).toBe("Сегодня");
  expect(remaining(1)).toBe("Завтра");
  expect(remaining(14)).toBe("Через 14 дней");
});
it("не показывает время, если известна только дата", () => {
  render(<DeadlineBadge entry={entry} detail />);
  expect(screen.getByText(/Регистрация до/).textContent).not.toContain(":");
  expect(screen.getByText(/только дату/)).toBeTruthy();
});
it("показывает в обзоре один экземпляр и учитывает персональные настройки", () => {
  const props = {entries:[entry, {...entry,id:"b",title:"Устарело", verificationStatus:"stale"},
    {...entry,id:"c",title:"Прошло",deadline:{...entry.deadline!,closed:true}}], state, open:()=>{}};
  const {rerender} = render(<DeadlinePanel {...props} overview />);
  expect(screen.getAllByRole("button")).toHaveLength(1);
  rerender(<DeadlinePanel {...props} overview={false} />);
  expect(screen.getAllByRole("button")).toHaveLength(1);
  rerender(<DeadlinePanel {...props} state={{...state,reminderDays:[]}} overview={false} />);
  expect(screen.queryByRole("button")).toBeNull();
});
