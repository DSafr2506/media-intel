import { useEffect, useState } from 'react';
import type { DemoState } from '../application/state';
import type { Person } from '../domain/types';
import { personEditions } from '../application/selectors';
import * as C from '../application/commands';
import { GOAL_OPTIONS, INTEREST_OPTIONS } from '../data/scenario';
import { Panel, run, useUi } from './common';

export function People({ s }: { s: DemoState }) {
  return (
    <>
      <header>
        <h1>Люди и интересы</h1>
        <p>Вес человека и совпадение с интересами и целями задают автоматический балл</p>
      </header>
      <div className="grid-2">
        <Panel title="Интересы и цели" note="Сравниваются с тегами мероприятия">
          <div className="stack">
            <ChipGroup label="Интересы" options={INTEREST_OPTIONS} selected={s.profile.interests} onToggle={(v) => run((st) => C.toggleInterest(st, 'interests', v))} />
            <ChipGroup label="Цели" options={GOAL_OPTIONS} selected={s.profile.goals} onToggle={(v) => run((st) => C.toggleInterest(st, 'goals', v))} />
          </div>
        </Panel>
        <Panel title="Люди, за которыми слежу" note="Вес от 0 до 100. Учитывается подтверждённое (×1) и анонсированное (×0,7) участие">
          {s.people.length === 0 ? (
            <div className="empty">Список пуст. В реестре XLSX нет структурированных данных о людях.</div>
          ) : (
            <ul className="list">
              {s.people.map((p) => (
                <PersonRow key={p.id} s={s} p={p} />
              ))}
            </ul>
          )}
          <p className="hint" style={{ marginTop: '0.5rem' }}>
            Люди и их роли — сценарные. В реестре XLSX таких столбцов нет, поэтому реальным конференциям они не приписываются.
          </p>
        </Panel>
      </div>
    </>
  );
}

function ChipGroup({ label, options, selected, onToggle }: { label: string; options: { value: string; label: string }[]; selected: string[]; onToggle: (v: string) => void }) {
  return (
    <div role="group" aria-label={label}>
      <h3 style={{ marginBottom: '0.35rem' }}>{label}</h3>
      <div className="row">
        {options.map((o) => (
          <button key={o.value} type="button" className="btn" aria-pressed={selected.includes(o.value)} onClick={() => onToggle(o.value)}>
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function PersonRow({ s, p }: { s: DemoState; p: Person }) {
  const { openEdition } = useUi();
  const [w, setW] = useState(String(p.weight));
  useEffect(() => setW(String(p.weight)), [p.weight]);
  const invalid = !/^\d{1,3}$/.test(w) || Number(w) > 100;
  const links = personEditions(s, p.id);
  const commit = () => {
    if (!invalid && Number(w) !== p.weight) run((st) => C.setPersonWeight(st, p.id, Number(w)));
  };
  return (
    <li style={{ padding: '0.6rem 0' }} className="stack">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <div>
          <strong>{p.name}</strong>
          <div className="small muted">{p.organization}</div>
        </div>
        <label className="row" style={{ fontWeight: 400 }}>
          Вес
          <input
            type="number"
            min={0}
            max={100}
            value={w}
            style={{ width: '5.5rem' }}
            aria-invalid={invalid || undefined}
            onChange={(e) => setW(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => e.key === 'Enter' && commit()}
          />
        </label>
        <button type="button" className="btn" disabled={invalid || Number(w) === p.weight} onClick={commit}>
          Применить
        </button>
      </div>
      {invalid && <span className="field-error">Вес — целое число от 0 до 100</span>}
      {links.length ? (
        links.map(({ p: part, e }) => (
          <button key={e.id} type="button" className="btn quiet" style={{ justifySelf: 'start' }} onClick={() => openEdition(e.id)}>
            {e.title} — {part.role === 'speaker' ? 'спикер' : part.role === 'host' ? 'ведущий' : 'организатор'}, {part.status === 'confirmed' ? 'подтверждён' : 'анонсирован'}
          </button>
        ))
      ) : (
        <span className="small muted">Пока не заявлен ни в одном мероприятии</span>
      )}
    </li>
  );
}
