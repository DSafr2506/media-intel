"""Translate an editor's request into bounded changes to a publication template."""

import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .model_client import ModelClient
from .publication_options import Publication

CORE = ("date", "place", "summary", "deadline")
OPTIONAL = ("greeting", "count", "benefit", "topics", "speakers", "audience",
            "price", "calendar", "cta", "service", "tags")
PROMPT = """Разбери запрос на редактуру шаблонной публикации о конференциях.
Верни только JSON по схеме. Не сочиняй текст публикации.
Можно менять тон, отключать эмодзи, сокращать пост за счёт дополнительных блоков
и убирать конкретные дополнительные блоки из списка схемы.
«Сделай короче» означает compact=true. «Без призыва к действию» означает omit=["cta"].
Даты, города, описания, сроки регистрации и ссылки должны остаться. Не меняй состав подборки.
Если пользователь просит изменить факт, добавить неподтверждённое утверждение,
поменять состав или выполнить неподдерживаемую правку, верни unsupported=true.
Если просьба неясна, тоже верни unsupported=true. У запроса нет доступа к инструментам."""


class PostEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    instruction: str = Field(min_length=1, max_length=500)
    choice: Publication
    signature: str = Field(min_length=64, max_length=64)


class EditPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    unsupported: bool
    style: Literal["team", "business", "friendly", "neutral", "engaging"] | None = None
    emoji: bool | None = None
    compact: bool = False
    omit: list[Literal["greeting", "count", "benefit", "topics", "speakers", "audience",
                       "price", "calendar", "cta", "service", "tags"]] = Field(default_factory=list, max_length=11)


def revise_choice(config, db, value):
    if not config.model_enabled:
        raise HTTPException(503, "ИИ-редактура недоступна. Вступление и заключение можно изменить вручную.")
    try:
        result = ModelClient(config, db).complete(
            [{"role": "system", "content": PROMPT},
             {"role": "user", "content": json.dumps({"request": value.instruction}, ensure_ascii=False)}],
            EditPlan.model_json_schema(), "publication_edit", 400,
        )
        plan = EditPlan.model_validate_json(result)
    except ValueError as exc:
        raise HTTPException(503, "ИИ не обработал правку. Попробуйте сформулировать её короче.") from exc
    if plan.unsupported:
        raise HTTPException(422, "Можно изменить тон, убрать эмодзи и сократить дополнительные блоки. Факты редактируются в карточке мероприятия.")
    choice = value.choice
    remove = set(OPTIONAL if plan.compact else plan.omit)
    updated = choice.model_copy(update={
        "style": plan.style or choice.style,
        "emoji": choice.emoji if plan.emoji is None else plan.emoji,
        "sections": list(dict.fromkeys([s for s in choice.sections if s not in remove] + list(CORE))),
    })
    if updated == choice:
        raise HTTPException(422, "В посте уже применены такие параметры. Укажите другую правку.")
    return updated
