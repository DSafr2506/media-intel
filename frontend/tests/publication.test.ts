import { expect, it } from "vitest";
import { defaults, presets, range, blocks } from "../src/product/publicationOptions";

const dates = {
  start: "2027-01-01",
  limit: "2027-12-31",
  conference: "2027-03-31",
  local: "2027-01-14",
};

it("uses separate rolling periods capped at the end of the catalog year", () => {
  expect(defaults(dates, "conference").end).toBe(dates.conference);
  expect(defaults(dates, "local").end).toBe(dates.local);
  expect(range(dates, "month").end).toBe("2027-01-31");
  expect(range({ ...dates, start: "2027-12-29" }, "week").end).toBe(dates.limit);
});

it("applies editorial presets without carrying over event IDs", () => {
  const templates = presets(dates);
  expect(templates).toHaveLength(5);
  expect(templates.every((t) => !("ids" in t.options))).toBe(true);
  expect(templates.find((t) => t.id === "weekly")?.options.end).toBe("2027-01-07");
  expect(templates.find((t) => t.id === "manager")?.options.limit).toBe(5);
  expect(blocks("short")).toEqual(expect.arrayContaining(["summary", "date", "place", "deadline"]));
  expect(blocks("extended")).not.toContain("speakers");
});
