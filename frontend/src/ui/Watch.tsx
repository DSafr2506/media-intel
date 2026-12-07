import { useState } from 'react';
import type { DemoState } from '../application/state';
import type { RuleKind, RuleRoute, RuleScope } from '../domain/types';
import { activeMatches, allEditions } from '../application/selectors';
import * as C from '../application/commands';
import { validateRule, type RuleDraft } from '../domain/rules';
import { Panel, run, useUi } from './common';

const KINDS: [RuleKind, string, string][] = [
  ['company', 'Компания', 'Например, Демо Лаб'],
  ['person', 'Человек', 'Имя и фамилия'],
  ['keyword', 'Ключевое слово', 'Слово или фраза'],
  ['topic', 'Тема', 'Например, ИИ'],
  ['site', 'Сайт', 'example.ru или адрес страницы'],
];
const ROUTES: [RuleRoute, string][] = [
  ['inbox', 'В инбокс'],
  ['digest', 'В дайджест'],
  ['matchOnly', 'Только отметить совпадение'],
];
const SCOPE_LABEL = { all: 'Все записи', domain: 'Домен', page: 'Страница' } as const;

export function Watch({ s }: { s: DemoState }) {
  const { openEdition } = useUi();
  const [kind, setKind] = useState<RuleKind>('company');
  const [value, setValue] = useState('');
  const [aliases, setAliases] = useState('');
  const [ctx, setCtx] = useState('');
  const [scope, setScope] = useState<RuleScope>({ kind: 'all' });
  const [auto, setAuto] = useState(true);
  const [route, setRoute] = useState<RuleRoute>('inbox');
  const [errors, setErrors] = useState<string[]>([]);
  const [preview, setPreview] = useState<ReturnType<typeof C.previewRule> | null>(null);

  const draft = (): RuleDraft => ({
    kind,
    value,
    aliases: aliases.split(',').map((a) => a.trim()).filter(Boolean),
    personContext: kind === 'person' ? ctx : undefined,
    scope,
  });

  function doPreview() {
    const e = validateRule(draft(), s.rules);
    setErrors(e);
    setPreview(e.length ? null : C.previewRule(s, draft()));
  }

  function save() {
    const r = run((st) => C.addRule(st, draft(), { autoImportant: auto, route }));
    if (r.error) {
      setErrors(r.error.split('. '));
      return;
    }
    setErrors([]);
    setPreview(null);
    setValue('');
    setAliases('');
    setCtx('');
  }

  const placeholder = KINDS.find((k) => k[0] === kind)![2];
  const matches = activeMatches(s);

  return (
    <>
      <header>
        <h1>Слежу за…</h1>
        <p>Компании, люди, темы и сайты. Совпадение засчитывается только с цитатой-доказательством</p>
      </header>
      <div className="grid-2">
        <Panel title="Новое правило">
          <form
            className="stack"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
            onChange={() => setPreview(null)}
          >
            <fieldset>
              <legend>За чем следить</legend>
              <div className="radio-row">
                {KINDS.map(([k, label]) => (
                  <label key={k}>
                    <input type="radio" name="rule-kind" checked={kind === k} onChange={() => setKind(k)} /> {label}
                  </label>
                ))}
              </div>
            </fieldset>
            <label>
              Значение
              <input type="text" value={value} placeholder={placeholder} aria-invalid={errors.some((x) => /следить|домен или адрес/.test(x)) || undefined} onChange={(e) => setValue(e.target.value)} />
            </label>
            <label>
              Другие написания
              <input type="text" value={aliases} placeholder="через запятую, например Demo Lab" onChange={(e) => setAliases(e.target.value)} />
              <span className="hint">Регистр, ё/е, кавычки и формы ООО/АО учитываются автоматически</span>
            </label>
            {kind === 'person' && (
              <label>
                Компания или тема человека
                <input type="text" value={ctx} aria-invalid={errors.some((x) => /по человеку/.test(x)) || undefined} onChange={(e) => setCtx(e.target.value)} />
                <span className="hint">Совпадение — только если человек публично заявлен спикером, ведущим или организатором. Одного имени в тексте недостаточно</span>
              </label>
            )}
            <div className="row" style={{ alignItems: 'end' }}>
              <label style={{ flex: '0 0 11rem' }}>
                Где искать
                <select value={scope.kind} onChange={(e) => setScope({ kind: e.target.value as RuleScope['kind'], value: scope.value })}>
                  {Object.entries(SCOPE_LABEL).map(([k, l]) => (
                    <option key={k} value={k}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              {scope.kind !== 'all' && (
                <label style={{ flex: 1 }}>
                  {scope.kind === 'domain' ? 'Домен' : 'Адрес страницы'}
                  <input type="text" value={scope.value ?? ''} aria-invalid={errors.some((x) => /области/.test(x)) || undefined} onChange={(e) => setScope({ ...scope, value: e.target.value })} />
                </label>
              )}
            </div>
            <fieldset>
              <legend>Что делать при совпадении</legend>
              <div className="radio-row">
                {ROUTES.map(([r, l]) => (
                  <label key={r}>
                    <input type="radio" name="rule-route" checked={route === r} onChange={() => setRoute(r)} /> {l}
                  </label>
                ))}
              </div>
              <label style={{ display: 'flex', gap: '0.4rem', fontWeight: 400, marginTop: '0.4rem' }}>
                <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> Отмечать «Важно по правилу»
              </label>
            </fieldset>
            {errors.length > 0 && (
              <div className="notice error" role="alert">
                {errors.join('. ')}
              </div>
            )}
            {preview && (
              <div className="notice info" role="status" style={{ display: 'grid' }}>
                <strong>{preview.length ? `Совпадений в имеющихся данных: ${preview.length}` : 'В имеющихся данных совпадений нет. Измените запрос или область'}</strong>
                {preview.slice(0, 5).map(({ e, m }) => (
                  <span key={e.id} className="small">
                    {e.title} — поле «{m.field}»: «{m.quote}»
                  </span>
                ))}
                <span className="hint">Это предпросмотр, правило ещё не сохранено</span>
              </div>
            )}
            <div className="row">
              <button type="button" className="btn" onClick={doPreview}>
                Предпросмотр
              </button>
              <button type="submit" className="btn primary">
                Сохранить правило
              </button>
            </div>
          </form>
        </Panel>
        <Panel title="Мои правила" note="Выключенное правило хранит историю, но не подсвечивает и не присылает новое">
          {s.rules.length === 0 ? (
            <div className="empty">Правил пока нет. Начните с компании или человека, за которыми важно следить.</div>
          ) : (
            <ul className="list">
              {s.rules.map((r) => {
                const ms = s.matches.filter((m) => m.ruleId === r.id);
                const live = matches.filter((m) => m.ruleId === r.id);
                return (
                  <li key={r.id} style={{ padding: '0.6rem 0' }} className="stack">
                    <div className="row" style={{ justifyContent: 'space-between' }}>
                      <strong>{C.ruleTitle(r)}</strong>
                      <button type="button" className="btn" aria-pressed={r.isActive} onClick={() => run((st) => C.toggleRule(st, r.id))}>
                        {r.isActive ? 'Включено' : 'Выключено'}
                      </button>
                    </div>
                    <span className="small muted">
                      {r.aliases.length ? `Также: ${r.aliases.join(', ')} · ` : ''}
                      {r.personContext ? `Контекст: ${r.personContext} · ` : ''}
                      {SCOPE_LABEL[r.scope.kind]}
                      {r.scope.value ? ` ${r.scope.value}` : ''} · создано в день {r.createdDay}
                    </span>
                    <label className="small" style={{ maxWidth: '16rem' }}>
                      Куда направлять новые совпадения
                      <select value={r.route} onChange={(e) => run((st) => C.setRuleRoute(st, r.id, e.target.value as RuleRoute))}>
                        {ROUTES.map(([k, l]) => (
                          <option key={k} value={k}>
                            {l}
                          </option>
                        ))}
                      </select>
                    </label>
                    {(r.isActive ? live : ms).map((m) => {
                      const e = allEditions(s).find((x) => x.id === m.editionId);
                      return (
                        <button key={m.editionId} type="button" className="item" style={{ padding: '0.3rem 0' }} onClick={() => openEdition(m.editionId)}>
                          <span className="item-title small">{e?.title}</span>
                          <span className="item-meta">
                            {m.field}: «{m.quote}» · {m.historical ? 'найдено при сохранении' : `новое, день ${m.matchedDay}`}
                            {!r.isActive && <span className="tag">история</span>}
                          </span>
                        </button>
                      );
                    })}
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>
      </div>
    </>
  );
}
