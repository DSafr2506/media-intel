import type { LiveEntry } from "./Product";

export function summaryFor(entry: Pick<LiveEntry, "aiDescription" | "description" | "sourceOfficial" | "status" | "isInternal">) {
  if (entry.status === "cancelled" || entry.status === "disputed") return null;
  const generated = entry.aiDescription?.trim();
  if (generated) return { label: "ИИ-справка", text: generated };
  const raw = entry.description?.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  if (!raw || /^(tbd|уточняется|нет описания|[-—])\.?$/i.test(raw)) return null;
  const excerpt = raw.length > 350 ? raw.slice(0, 349).replace(/\s+\S*$/, "") + "…" : raw;
  return { label: entry.isInternal ? "Из внутреннего документа" : entry.sourceOfficial ? "От организатора" : "Из реестра", text: excerpt };
}

export function EventSummary({ entry }: { entry: LiveEntry }) {
  const summary = summaryFor(entry);
  if (!summary) return null;
  return <p className="event-summary">
    <strong>{summary.label}</strong> · {summary.text}
  </p>;
}
