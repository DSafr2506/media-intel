import type { Service } from "../domain/local-events";

export type Periods = Record<Service | "start" | "limit", string>;
export const periods = {
  week: "Неделя",
  fortnight: "Две недели",
  month: "Месяц",
  quarter: "Три месяца",
  year: "До конца года",
  custom: "Свой период",
};
export type Period = keyof typeof periods;

export const services = {
  conference: "Конференции и саммиты",
  summit: "Только саммиты",
  local: "Ивенты",
  all: "Все мероприятия",
};
export const formats = {
  standard: "Стандартная публикация",
  short: "Краткий дайджест",
  extended: "Расширенный обзор",
  single: "Один анонс",
  reminder: "Напоминание о регистрации",
  recommend: "Рекомендации по темам",
  weekly: "Еженедельная подборка",
  quarter: "Квартальная подборка",
};
export const styles = {
  team: "Корпоративный",
  business: "Деловой",
  friendly: "Дружелюбный",
  neutral: "Информационный",
  engaging: "Вовлекающий",
};
export const channels = {
  chat: "Корпоративный чат",
  telegram: "Telegram",
  email: "Электронная почта",
  portal: "Корпоративный портал",
  manager: "Для руководителя",
};
export const geography = {
  all: "Все локации",
  moscow: "Москва",
  spb: "Санкт-Петербург",
  both: "Москва и Петербург",
  russia: "Россия",
  abroad: "За рубежом",
  unknown: "География уточняется",
  online: "Можно онлайн",
};
export const sections = {
  greeting: "Приветствие",
  count: "Количество",
  date: "Дата и время",
  place: "Место",
  summary: "Справка ИИ",
  benefit: "Польза для команды",
  topics: "Темы",
  speakers: "Спикеры",
  audience: "Кому интересно",
  price: "Стоимость",
  deadline: "Срок регистрации",
  links: "Ссылки организатора",
  calendar: "Google Календарь",
  cta: "Призыв к обсуждению",
  service: "Ссылка на сервис",
  tags: "Хештеги",
};
export type Options = {
  verifiedOnly?: boolean;
  start: string;
  end: string;
  service: string;
  format: string;
  style: string;
  channel: string;
  language: string;
  geography: string;
  topics: string[];
  sections: string[];
  order: string;
  cost: string;
  attendance: string;
  limit: number;
  emoji: boolean;
  newOnly: boolean;
  excludePublished: boolean;
  deadlines: boolean;
  overlaps: string;
  variant: number;
};
export type Template = {
  id: string;
  name: string;
  period: Period;
  options: Options;
};
export type Choice = Options & {
  ids: string[];
  opening: string;
  closing: string;
};
export type HistoryItem = {
  choice: Choice;
  published: boolean;
  parts: string[];
  signature: string;
  at: string;
};
export type Library = { templates: Template[]; history: HistoryItem[] };

export function range(p: Periods, period: Period) {
  const first = new Date(p.start + "T00:00:00Z");
  const monthEnd = new Date(
    Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 2, 0),
  );
  const next = new Date(
    Date.UTC(
      first.getUTCFullYear(),
      first.getUTCMonth() + 1,
      Math.min(first.getUTCDate(), monthEnd.getUTCDate()),
    ),
  );
  const candidate =
    period === "week"
      ? new Date(+first + 6 * 86400000).toISOString().slice(0, 10)
      : period === "month"
        ? new Date(+next - 86400000).toISOString().slice(0, 10)
        : period === "quarter"
          ? p.conference
          : period === "fortnight"
            ? p.local
            : p.limit;
  return { start: p.start, end: candidate > p.limit ? p.limit : candidate };
}

export function blocks(format: string) {
  const base = [
    "greeting",
    "count",
    "date",
    "place",
    "summary",
    "price",
    "deadline",
    "links",
    "cta",
    "service",
  ];
  if (format === "short") return ["count", "date", "place", "summary", "deadline", "links"];
  if (["extended", "recommend", "single"].includes(format))
    return [...base, "benefit", "topics", "audience"];
  if (format === "reminder")
    return ["greeting", "date", "place", "deadline", "links", "cta"];
  return base;
}

export function defaults(p: Periods, initial: Service): Options {
  return {
    service: initial,
    ...range(p, initial === "local" ? "fortnight" : "quarter"),
    format: "standard",
    style: "team",
    channel: "chat",
    language: "ru",
    geography: "all",
    topics: [],
    sections: blocks("standard"),
    cost: "all",
    attendance: "all",
    limit: 0,
    order: "date",
    overlaps: "warn",
    emoji: true,
    newOnly: false,
    excludePublished: false,
    deadlines: false,
    variant: 0,
  };
}

export function presets(p: Periods): Template[] {
  const make = (
    id: string,
    name: string,
    period: Period,
    format: string,
    changes: Partial<Options>,
  ): Template => ({
    id,
    name,
    period,
    options: {
      ...defaults(p, "conference"),
      ...range(p, period),
      format,
      sections: blocks(format),
      ...changes,
    },
  });
  return [
    make("weekly", "Еженедельный дайджест", "week", "weekly", {
      service: "local",
      geography: "both",
    }),
    make("quarter", "Конференции на квартал", "quarter", "quarter", {}),
    make("manager", "Для руководителя", "quarter", "recommend", {
      service: "all",
      order: "relevance",
      limit: 5,
      channel: "manager",
      style: "business",
      emoji: false,
    }),
    make("team", "Для команды", "fortnight", "standard", {
      service: "all",
      style: "friendly",
    }),
    make("deadline", "Последний шанс", "year", "reminder", {
      service: "all",
      deadlines: true,
    }),
  ];
}
