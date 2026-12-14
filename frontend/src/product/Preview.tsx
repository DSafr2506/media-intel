import { registryEditions } from "../data/registry";
import { Workspace, type LiveEntry } from "./Product";

// Static Pages only uses the repository snapshot, never a personal account.
const entries: LiveEntry[] = registryEditions.map(e => ({
  id: e.id, editionId: e.id, revision: e.id, service: "conference",
  title: e.title, eventType: /саммит|summit/i.test(e.title) ? "summit" : "conference",
  city: e.city === "Москва" ? "moscow" : e.city === "Санкт-Петербург" ? "spb"
    : e.city?.toLowerCase() === "онлайн" ? "online" : "other",
  cityLabel: e.city, registryCountry: e.country, address: "", venue: "",
  start: e.range ? e.range.start + ":00+03:00" : null,
  end: e.range ? e.range.end + ":00+03:00" : null,
  allDay: true, sourceUrl: e.website || "", registrationUrl: "",
  sourceOfficial: false, checkedAt: null, evidence: {}, status: "pending",
  price: e.priceRaw || "", description: e.description, topics: e.tags,
  verificationReason: "Предварительные сведения из реестра", isDemo: true,
}));

export function Preview() {
  return <Workspace preview={entries} />;
}
