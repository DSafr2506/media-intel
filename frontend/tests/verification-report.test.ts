import { expect, it } from "vitest";
import { verificationReport } from "../src/product/verificationReport";

it("counts each edition once and separates search limits from conflicting data", () => {
  const entry = { title: "Test", editionId: "a", verificationStatus: "pending",
    announcement: { status: "missing", reason: "page_limit", checkedAt: "" } };
  const report = verificationReport([
    entry, entry, { title: "No registry ID" },
    { ...entry, editionId: "b", verificationStatus: "verified" },
    { ...entry, editionId: "c", verificationStatus: "disputed" },
  ]);
  expect(report.total).toBe(3);
  expect(report.verified).toBe(1);
  expect(report.groups).toHaveLength(3);
  expect(report.groups[0][0]).toContain("лимита");
});
