import type { DemoState } from './state';
import type { Edition, Evidence } from '../domain/types';
import { allEditions, evidenceById, factOf, isRegistrationOpen, openConflicts, taskSuggestions, today, activeMatches } from './selectors';
import { formatDate } from '../domain/time';
import { ruleTitle } from './commands';

const DECISION_LABEL = { considering: 'Рассматриваю', planning: 'Планирую', skipping: 'Пропускаю' } as const;
const LEVEL_LABEL = { critical: 'Критично', important: 'Важно', interesting: 'Интересно' } as const;

export interface DigestItem {
  text: string;
  editionId?: string;
}

export interface Digest {
  sections: { title: string; items: DigestItem[]; empty: string }[];
}

/** Итоги по текущему состоянию. Текст заметок не включается. */
export function buildDigest(s: DemoState): Digest {
  const title = (id?: string) => allEditions(s).find((e) => e.id === id)?.title ?? '—';
  const t = today(s);
  const fresh = s.editions.filter((e) => (e.arrivedDay ?? 1) > 1);
  const tasksOpen = s.tasks.filter((x) => x.status === 'open');
  const ruleById = new Map(s.rules.map((r) => [r.id, r]));
  const routed = activeMatches(s).filter((m) => !m.historical && ruleById.get(m.ruleId)?.route !== 'matchOnly');

  return {
    sections: [
      { title: 'Новые мероприятия', empty: 'Новых нет', items: fresh.map((e) => ({ text: `${e.title} · ${e.origin === 'manual' ? 'добавлено вручную' : 'сценарий'}`, editionId: e.id })) },
      { title: 'Изменения', empty: 'Изменений нет', items: s.changes.map((c) => ({ text: `${title(c.editionId)}: ${c.field.toLowerCase()} ${c.old} → ${c.new}`, editionId: c.editionId })) },
      {
        title: 'Сроки',
        empty: 'Известных сроков нет',
        items: s.deadlines.map((d) => ({
          text: `${title(d.editionId)}: регистрация до ${formatDate(d.dueDate)} — ${d.dueDate >= t ? 'открыта' : 'закрыта'}`,
          editionId: d.editionId,
        })),
      },
      { title: 'Решения', empty: 'Решений пока нет', items: s.decisions.map((d) => ({ text: `${title(d.editionId)}: ${DECISION_LABEL[d.action]}`, editionId: d.editionId })) },
      {
        title: 'Задачи',
        empty: 'Задач нет',
        items: s.tasks.map((x) => ({
          text: `${x.title} — ${x.status === 'done' ? 'выполнена' : x.dueDate && x.dueDate < t ? 'просрочена' : 'открыта'}`,
          editionId: x.editionId,
        })),
      },
      {
        title: 'Мои пометки',
        empty: 'Пометок нет',
        items: s.marks.map((m) => ({ text: `${title(m.editionId)}: ${[m.isPinned ? 'закреплено' : '', m.level ? LEVEL_LABEL[m.level] : ''].filter(Boolean).join(', ')}`, editionId: m.editionId })),
      },
      {
        title: 'Совпадения правил',
        empty: 'Новых совпадений нет',
        items: routed.map((m) => {
          const r = ruleById.get(m.ruleId)!;
          return { text: `${ruleTitle(r)} → ${title(m.editionId)} (${m.field}; ${r.route === 'digest' ? 'в дайджест' : 'в инбокс'})`, editionId: m.editionId };
        }),
      },
      { title: 'Конфликты', empty: 'Конфликтов нет', items: openConflicts(s).map((c) => ({ text: `${c.a.title} пересекается с «${c.b.title}»`, editionId: c.a.editionId ?? c.b.editionId })) },
      {
        title: 'Следующие действия',
        empty: 'Всё сделано',
        items: [
          ...s.facts.filter((f) => f.status === 'disputed').map((f) => ({ text: `Проверить: ${title(f.editionId)} — источники расходятся`, editionId: f.editionId })),
          ...tasksOpen.map((x) => ({ text: `Завершить: ${x.title}`, editionId: x.editionId })),
          ...taskSuggestions(s).map((x) => ({ text: `Предложено: ${x.title}`, editionId: x.editionId })),
        ],
      },
    ],
  };
}

export interface Draft {
  text?: string;
  evidence: Evidence[];
  omitted: string[];
  error?: string;
}

/** Черновик поста: только подтверждённые сценарием факты с доказательствами. */
export function buildDraft(s: DemoState, e: Edition): Draft {
  const omitted = ['Заметки и пометки — не публикуются'];
  if (e.origin !== 'scenario') {
    return {
      evidence: [],
      omitted,
      error: e.origin === 'registry'
        ? 'Недостаточно подтверждённых фактов для черновика: метка реестра сама по себе поля не подтверждает'
        : 'Недостаточно подтверждённых фактов для черновика: у ручной записи нет доказательств',
    };
  }
  const used = new Set<string>();
  const lines = [`${e.title}`];
  const take = (field: Parameters<typeof factOf>[2], label: string, fmt = (v: string) => v) => {
    const f = factOf(s, e.id, field);
    if (!f) return;
    if (f.status === 'disputed') {
      omitted.push(`${label} — источники расходятся`);
      return;
    }
    f.evidenceIds.forEach((id) => used.add(id));
    lines.push(`${label}: ${fmt(f.value)}`);
  };
  take('date', 'Дата', formatDate);
  take('time', 'Время');
  take('city', 'Город');
  take('organizer', 'Организатор');
  const speakers = s.participations.filter((p) => p.editionId === e.id && p.status === 'confirmed');
  for (const p of speakers) {
    const person = s.people.find((x) => x.id === p.personId);
    if (!person) continue;
    p.evidenceIds.forEach((id) => used.add(id));
    lines.push(`${p.role === 'speaker' ? 'Спикер' : p.role === 'host' ? 'Ведущий' : 'Организатор'}: ${person.name}`);
  }
  if (isRegistrationOpen(s, e.id)) {
    const d = s.deadlines.find((x) => x.editionId === e.id)!;
    d.evidenceIds.forEach((id) => used.add(id));
    lines.push(`Регистрация до ${formatDate(d.dueDate)}`);
  } else if (s.deadlines.some((x) => x.editionId === e.id)) {
    omitted.push('Регистрация — срок прошёл');
  }
  omitted.push('Программа — не опубликована');
  if (used.size === 0) return { evidence: [], omitted, error: 'Недостаточно подтверждённых фактов для черновика' };
  if (e.website) lines.push('', e.website);
  return {
    text: lines.join('\n'),
    evidence: [...used].map((id) => evidenceById(s, id)).filter((x): x is Evidence => !!x),
    omitted,
  };
}
