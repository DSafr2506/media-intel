import raw from './registry.json';
import type { Edition, Evidence } from '../domain/types';
import { parseRegistryDate } from '../domain/dates';

interface RawEdition {
  id: string;
  number: number;
  title: string;
  year: number;
  quarter?: string;
  month?: string;
  dateRaw: string;
  geography?: string;
  country?: string;
  city?: string;
  topic?: string;
  description?: string;
  website?: string;
  priceRaw?: string;
  reliabilityLabel?: string;
  stage?: string;
  comment?: string;
  auditRaw?: string;
  auditUrl?: string;
  sourceRef: { sheet: string; row: number };
}

export interface RegistrySummary {
  total: number;
  geography: Record<string, number>;
  quarters: Record<string, number>;
  reliability: Record<string, number>;
  stage: Record<string, number>;
  tbd: number;
  priceUnknown: number;
  china: { rows: number; matched: number; countries: Record<string, number> };
}

interface RegistryFile {
  loaded: boolean;
  reason?: string;
  snapshotId?: string;
  file?: string;
  editions: RawEdition[];
  summary: RegistrySummary | null;
  warnings: string[];
}

const file = raw as unknown as RegistryFile;

export const registryInfo = {
  loaded: file.loaded,
  reason: file.reason,
  snapshotId: file.snapshotId ?? null,
  file: file.file,
  summary: file.summary,
  warnings: file.warnings,
};

function tagsOf(topic?: string): string[] {
  return (topic ?? '')
    .split(/[,;/]/)
    .map((t) => t.trim().toLowerCase())
    .filter(Boolean);
}

export const registryEditions: Edition[] = file.editions.map((r) => ({
  id: r.id,
  origin: 'registry',
  title: r.title,
  year: r.year,
  quarter: r.quarter,
  month: r.month,
  dateRaw: r.dateRaw,
  geography: r.geography,
  country: r.country,
  city: r.city,
  topic: r.topic,
  description: r.description,
  website: r.website,
  priceRaw: r.priceRaw,
  reliabilityLabel: r.reliabilityLabel,
  stage: r.stage,
  comment: r.comment,
  auditRaw: r.auditRaw,
  sourceRef: r.sourceRef,
  tags: tagsOf(r.topic),
  range: parseRegistryDate(r.dateRaw, r.month, r.year),
  eventStatus: 'active',
}));

export const auditUrls: Record<string, string | undefined> = Object.fromEntries(file.editions.map((r) => [r.id, r.auditUrl]));

/** Доказательство из реестра: лист и строка. Метка автора реестра, без живой проверки. */
export function registryEvidence(e: Edition): Evidence | undefined {
  if (e.origin !== 'registry' || !e.sourceRef) return undefined;
  return {
    id: `ev-${e.id}`,
    sourceId: 'src-registry',
    quote: e.title,
    sheet: e.sourceRef.sheet,
    row: e.sourceRef.row,
    column: 'A–Q',
  };
}
