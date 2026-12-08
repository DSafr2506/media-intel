import { describe, it, expect } from 'vitest';
import { createStore, STORAGE_KEY } from '../src/application/store';
import { initialState } from '../src/application/state';
import * as C from '../src/application/commands';

function memory(fail = false) {
  const data = new Map<string, string>();
  return {
    data,
    fail,
    getItem: (k: string) => data.get(k) ?? null,
    setItem(k: string, v: string) {
      if (this.fail) throw new Error('quota');
      data.set(k, v);
    },
  };
}

describe('хранилище', () => {
  it('восстанавливает день и пометки, отключает старые отслеживания', () => {
    const mem = memory();
    const a = createStore(mem);
    a.dispatch(C.advanceDay);
    a.dispatch((s) => C.setMark(s, 'scn-A', 'critical', 1));
    a.dispatch((s) => C.saveNote(s, 'scn-A', 'Сохранить контекст встречи', 'private', 1));
    a.dispatch((s) => C.addRule(s, { kind: 'company', value: 'Демо Лаб', aliases: [], scope: { kind: 'all' } }, { autoImportant: false, route: 'inbox' }));
    const b = createStore(mem);
    expect(b.get().state.day).toBe(2);
    expect(b.get().state.marks).toHaveLength(1);
    expect(b.get().state.rules).toHaveLength(0);
    expect(b.get().state.notes[0].body).toBe('Сохранить контекст встречи');
  });
  it('ошибка записи оставляет прежнее состояние и даёт повторить', () => {
    const mem = memory();
    const st = createStore(mem);
    mem.fail = true;
    st.dispatch(C.advanceDay);
    expect(st.get().state.day).toBe(1);
    expect(st.get().status.saveError).toBeDefined();
    mem.fail = false;
    st.retrySave();
    expect(st.get().state.day).toBe(2);
    expect(st.get().status.saveError).toBeUndefined();
  });
  it('невалидное сохранение открывает старт и не перезаписывает строку до сброса', () => {
    const mem = memory();
    mem.data.set(STORAGE_KEY, '{"schemaVersion":99}');
    const st = createStore(mem);
    expect(st.get().state.day).toBe(1);
    expect(st.get().status.invalidSaved).toBeDefined();
    st.dispatch(C.advanceDay);
    expect(mem.data.get(STORAGE_KEY)).toBe('{"schemaVersion":99}');
    st.reset(initialState());
    expect(JSON.parse(mem.data.get(STORAGE_KEY)!).day).toBe(1);
  });
  it('после события другой вкладки изменения блокируются', () => {
    const st = createStore(memory());
    st.lock();
    const r = st.dispatch(C.advanceDay);
    expect(r.error).toMatch(/другой вкладке/);
    expect(st.get().state.day).toBe(1);
  });
});
