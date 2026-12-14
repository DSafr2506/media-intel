import { expect, it } from "vitest";
import { summaryFor } from "../src/product/EventSummary";

const entry = { sourceOfficial: false, status: "pending" as const, description: "<b>Данные</b> и аналитика" };
it("обозначает происхождение описаний", () => {
  expect(summaryFor(entry)).toEqual({ label: "Из реестра", text: "Данные и аналитика" });
  expect(summaryFor({ ...entry, sourceOfficial: true })?.label).toBe("От организатора");
  expect(summaryFor({ ...entry, aiDescription: "Доклад" })).toEqual({ label: "ИИ-справка", text: "Доклад" });
});
it("не показывает пустые или спорные описания", () => {
  expect(summaryFor({ ...entry, status: "disputed" })).toBeNull();
  expect(summaryFor({ ...entry, status: "cancelled" })).toBeNull();
  expect(summaryFor({ ...entry, description: "Уточняется" })).toBeNull();
  expect(summaryFor({ ...entry, description: "Данные ".repeat(100) })?.text.length).toBeLessThanOrEqual(350);
});
