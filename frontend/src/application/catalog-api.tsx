import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import type { LocalEntry } from '../domain/local-events';

export async function api<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const response = await fetch(`/api/${path}`, body === undefined ? undefined : {
    method, headers: { 'Content-Type': 'application/json', 'X-Media-Intel': 'local' }, body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === 'string' ? error.detail : `Ошибка сервера (${response.status})`);
  }
  return response.json();
}

interface CatalogState {
  entries: LocalEntry[];
  connected: boolean;
  loading: boolean;
  refresh: () => void;
}
const CatalogContext = createContext<CatalogState>({ entries: [], connected: false, loading: false, refresh: () => {} });
export const useCatalog = () => useContext(CatalogContext);

export function CatalogProvider({ children }: { children: ReactNode }) {
  const [entries, setEntries] = useState<LocalEntry[]>([]);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((n) => n + 1), []);
  useEffect(() => {
    let alive = true;
    const load = () => api<{ entries: LocalEntry[] }>('events?dataset=live').then((r) => {
      if (alive) { setEntries(r.entries); setConnected(true); setLoading(false); }
    }).catch(() => { if (alive) { setConnected(false); setLoading(false); } });
    void load();
    const timer = setInterval(load, 30_000);
    return () => { alive = false; clearInterval(timer); };
  }, [version]);
  return <CatalogContext.Provider value={{ entries, connected, loading, refresh }}>{children}</CatalogContext.Provider>;
}
