import { createContext, useContext, useState, type ReactNode } from 'react';
import type { Edition, Evidence, MarkLevel } from '../domain/types';
import type { DemoState } from '../application/state';
import type { Confidence } from '../application/selectors';
import { sourceLabel } from '../application/selectors';
import { store } from '../application/store';
import type { Result } from '../application/commands';

export type View = 'today' | 'events' | 'local' | 'telegram' | 'settings' | 'calendar' | 'inbox' | 'summary';

export interface UiApi {
  view: View;
  setView: (v: View) => void;
  openEdition: (id: string) => void;
  openAssistant: () => void;
  selectedId: string | null;
}

export const UiContext = createContext<UiApi>(null!);
export const useUi = () => useContext(UiContext);

export function run(cmd: (s: DemoState) => Result): Result {
  return store.dispatch(cmd);
}

/** Внешние ссылки из реестра — только http(s). */
export function safeHref(url?: string): string | undefined {
  return url && /^https?:\/\//i.test(url.trim()) ? url.trim() : undefined;
}

export const LEVEL_LABEL: Record<MarkLevel, string> = { critical: 'Критично', important: 'Важно', interesting: 'Интересно' };

export function OriginTag({ e }: { e: Edition }) {
  if (e.origin === 'registry') return <span className="tag registry">Реестр · строка {e.sourceRef?.row}</span>;
  if (e.origin === 'scenario') return <span className="tag scenario">Сценарий</span>;
  return <span className="tag manual">Вручную</span>;
}

export function ConfidenceTag({ c }: { c: Confidence }) {
  return <span className={`tag ${c.tone === 'neutral' ? '' : c.tone}`}>{c.label}</span>;
}

export function MarkBadges({ level, pinned }: { level?: MarkLevel; pinned?: boolean }) {
  return (
    <>
      {pinned && <span className="mark pinned">Закреплено</span>}
      {level && <span className={`mark ${level}`}>{LEVEL_LABEL[level]}</span>}
    </>
  );
}

export function EvidenceQuote({ s, ev }: { s: DemoState; ev: Evidence }) {
  const where = ev.sheet ? `${sourceLabel(s, ev.sourceId)}, лист «${ev.sheet}», строка ${ev.row}` : sourceLabel(s, ev.sourceId);
  const health = s.sources.find((x) => x.id === ev.sourceId)?.health;
  return (
    <blockquote className="quote" style={{ margin: 0 }}>
      {ev.quote}
      <cite>
        {where}
        {ev.observedDay ? `, видели в день ${ev.observedDay}` : ''}
        {health === 'down' ? ' — источник сейчас недоступен' : ''}
      </cite>
    </blockquote>
  );
}

export function Panel({ title, note, children, action }: { title: string; note?: string; children: ReactNode; action?: ReactNode }) {
  return (
    <section className="panel" aria-label={title}>
      <header>
        <div>
          <h2>{title}</h2>
          {note && <p>{note}</p>}
        </div>
        {action}
      </header>
      <div className="panel-body">{children}</div>
    </section>
  );
}

/** Кнопка с подтверждением вторым нажатием — без системных диалогов. */
export function ConfirmButton({ label, confirmLabel, onConfirm, className = 'btn', disabled, warning }: { label: string; confirmLabel: string; onConfirm: () => void; className?: string; disabled?: boolean; warning?: string }) {
  const [armed, setArmed] = useState(false);
  if (!armed) {
    return (
      <button type="button" className={className} disabled={disabled} onClick={() => setArmed(true)}>
        {label}
      </button>
    );
  }
  return (
    <span className="row" role="group" aria-label={`Подтверждение: ${label}`}>
      {warning && <span className="small">{warning}</span>}
      <button
        type="button"
        className="btn primary"
        autoFocus
        onClick={() => {
          setArmed(false);
          onConfirm();
        }}
      >
        {confirmLabel}
      </button>
      <button type="button" className="btn" onClick={() => setArmed(false)}>
        Отмена
      </button>
    </span>
  );
}
