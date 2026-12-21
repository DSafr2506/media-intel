import { describe, expect, it } from "vitest";
import { schedule } from "../src/product/Conflicts";
import type { LiveEntry, State } from "../src/product/Product";

const a = {
  id: "a",
  title: "A",
  start: "2027-01-15T10:00:00+03:00",
  end: "2027-01-15T12:00:00+03:00",
  city: "moscow",
  address: "A",
} as LiveEntry;
const b = {
  ...a,
  id: "b",
  title: "B",
  start: "2027-01-15T08:30:00Z",
  end: "2027-01-15T10:00:00Z",
};
const plan: State = {
  plans: ["a", "b"].map((event_id) => ({
    event_id,
    decision: "going",
    note: "",
    visibility: "private",
    revision: 1,
  })),
  teamNotes: [],
  devices: [],
  telegram: null,
};

describe("Пересечения", () => {
  it("различает каталог, личный план и принятый конфликт", () => {
    expect(schedule([a, b], null).badges.get("a")).toMatchObject({
      total: 1,
      exact: 0,
    });
    const result = schedule([b, a], plan, "a");
    expect(result.matches).toMatchObject([
      { durationMinutes: 30, otherTitle: "B", planned: true },
    ]);
    expect(result.badges.get("b")?.exact).toBe(1);
    expect(
      schedule([b, a], {
        ...plan,
        conflicts: [{ eventA: "a", eventB: "b", status: "accepted" }],
      }).badges.get("a")?.accepted,
    ).toBe(1);
  });
  it("игнорирует отмены, отсутствие дат и смежные интервалы", () => {
    for (const change of [
      { status: "cancelled" as const },
      { start: null },
      { start: a.end },
    ]) {
      expect(schedule([a, { ...b, ...change }], plan).badges.size).toBe(0);
    }
  });
  it("предупреждает о дороге и совпадении дат без точного времени", () => {
    const trip = { ...b, start: a.end, address: "B" };
    expect(schedule([a, trip], plan).badges.get("b")?.possible).toBe(1);
    expect(schedule([a, { ...trip, city: "online" }], plan).badges.size).toBe(
      0,
    );
    expect(
      schedule([a, { ...b, allDay: true }], plan).badges.get("a")?.possible,
    ).toBe(1);
  });
});

it("показывает занятость Google только для собственного участия", () => {
  const busy = {
    conflictId: "busy",
    eventA: "a",
    scope: "personal",
    type: "external_busy",
    certainty: "exact",
    severity: "high",
    status: "open",
    reason: "Занято",
    detectedAt: "2027-01-01T10:00:00Z",
    scheduleRevision: 1,
    overlapStart: a.start,
    overlapEnd: a.end,
    durationMinutes: 120,
  } as const;
  const result = schedule([a], plan, "a", [busy]);
  expect(result.unresolved).toBe(1);
  expect(result.matches[0].otherTitle).toBe("Личный календарь Google");
  expect(schedule([a], null, "a", [busy]).matches).toHaveLength(0);
  expect(
    schedule([a], plan, "a", [{ ...busy, status: "accepted" }]).unresolved,
  ).toBe(0);
});
