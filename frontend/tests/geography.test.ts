import { describe, it, expect } from "vitest";
import { online, region } from "../src/product/Geography";
import { registryEditions } from "../src/data/registry";

describe("География", () => {
  it("разделяет страну и формат", () => {
    const entry = { city: "online", country: "Канада" } as const;
    expect(region(entry)).toBe("abroad");
    expect(online(entry)).toBe(true);
    expect(online({ city: "other", attendanceMode: "hybrid" })).toBe(true);
    expect(region({ city: "online" })).toBe("unknown");
  });
  it("учитывает приоритет карточки и расхождения", () => {
    expect(region({ city: "other", country: " РФ ", registryCountry: "США" })).toBe("russia");
    expect(region({ city: "other", country: "Russian   Federation" })).toBe("russia");
    expect(region({ city: "other", registryCountry: "Китай" })).toBe("abroad");
    expect(region({ city: "spb", country: "Китай" })).toBe("unknown");
    expect(region({ city: "moscow" })).toBe("russia");
  });
  it("не относит неопределённые страны к зарубежным", () => {
    for (const e of registryEditions.filter(e => e.country === "Уточняется")) {
      expect(region({ city: "other", registryCountry: e.country })).toBe("unknown");
    }
  });
});
