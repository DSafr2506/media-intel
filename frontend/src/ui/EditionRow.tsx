import type { Edition } from '../domain/types';
import type { DemoState } from '../application/state';
import { activeMatches, markOf, rangeOf, scoresOf } from '../application/selectors';
import { formatRange } from '../domain/time';
import { ConfidenceTag, MarkBadges, OriginTag, useUi } from './common';

export function dateText(s: DemoState, e: Edition): string {
  const r = rangeOf(s, e);
  if (r) return formatRange(r.start, r.end, r.allDay);
  if (/^tbd$/i.test(e.dateRaw)) return `Точная дата не указана · ${(e.month ?? '').toLowerCase()} ${e.year}`;
  return `${e.dateRaw}${e.month ? ` · ${e.month.toLowerCase()} ${e.year}` : ''}`;
}

export function priceText(e: Edition): string | undefined {
  if (!e.priceRaw) return undefined;
  return /^стоимость уточняется$/i.test(e.priceRaw.trim()) ? 'Стоимость уточняется' : e.priceRaw;
}

interface Props {
  s: DemoState;
  e: Edition;
  show?: 'auto' | 'urgency' | 'none';
}

export function EditionRow({ s, e, show = 'auto' }: Props) {
  const { openEdition, selectedId } = useUi();
  const sc = scoresOf(s, e);
  const mark = markOf(s, e.id);
  const ruleIds = new Set(activeMatches(s).filter((m) => m.editionId === e.id).map((m) => m.ruleId));
  const auto = s.rules.some((r) => ruleIds.has(r.id) && r.autoImportant);
  const reasons = show === 'urgency' ? [sc.urgency.reason] : sc.auto.reasons;
  return (
    <button type="button" className="item" aria-current={selectedId === e.id} onClick={() => openEdition(e.id)}>
      <span className="item-title">{e.title}</span>
      <span className="item-meta">
        <span>{dateText(s, e)}</span>
        {e.city && <span>· {e.city}</span>}
        <OriginTag e={e} />
        <ConfidenceTag c={sc.confidence} />
        <MarkBadges level={mark?.level} pinned={mark?.isPinned} />
        {ruleIds.size > 0 && <span className="tag rule">{auto ? 'Важно по правилу' : 'Совпало с правилом'}</span>}
      </span>
      {show !== 'none' && (
        <span className="reasons">
          {show === 'auto' ? (
            <>
              Балл <span className="score">{sc.auto.value}</span>
              {reasons.length ? ` — ${reasons.join('; ')}` : ''}
            </>
          ) : (
            <>
              Срочность <span className="score">{sc.urgency.value}</span> — {sc.urgency.reason}
            </>
          )}
        </span>
      )}
    </button>
  );
}
