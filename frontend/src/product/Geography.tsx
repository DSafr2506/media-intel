import countries from "../data/geography.json";
import type { LocalEntry } from "../domain/local-events";

type Place = Pick<LocalEntry, "country" | "city" | "attendanceMode"> & { registryCountry?: string };
const labels = { russia: "Россия", abroad: "За рубежом", unknown: "География уточняется" };
export type Region = keyof typeof labels;

export function region(entry: Place): Region {
  const country = (entry.country?.trim() || entry.registryCountry || "")
    .trim().toLowerCase().replace(/\s+/g, " ");
  const domesticCity = entry.city === "moscow" || entry.city === "spb";
  if (countries.unknown.includes(country)) return domesticCity ? "russia" : "unknown";
  if (countries.russia.includes(country)) return "russia";
  return domesticCity ? "unknown" : "abroad";
}

export function online(entry: Place) {
  return entry.attendanceMode === "online" || entry.attendanceMode === "hybrid" ||
    (!entry.attendanceMode && entry.city === "online");
}

export function GeographyBadge({ entry }: { entry: Place }) {
  const area = region(entry);
  return <span className="geo-badges">
    <span className="geo-badge" data-area={area}>{labels[area]}</span>
    {online(entry) && <span className="geo-badge" data-area="online">Онлайн</span>}
  </span>;
}

export function GeographyFilter({ value, change }: {
  value: Region | "all"; change: (value: Region | "all") => void;
}) {
  return <label>География
    <select value={value} onChange={event => change(event.target.value as Region | "all")}>
      <option value="all">Все страны</option>
      {Object.entries(labels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
    </select>
  </label>;
}
