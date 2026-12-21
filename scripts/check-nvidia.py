#!/usr/bin/env python3
"""Two live requests against a disposable database, with no calendar or chat writes."""

import json
import argparse
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import dotenv_values  # noqa: E402
from backend.service.config import Config  # noqa: E402
from backend.service.storage import Storage  # noqa: E402
from backend.service.cli import migrate  # noqa: E402
from backend.service.models import ModelGateway  # noqa: E402
from backend.service.drafts import generate_briefs  # noqa: E402
from backend.service.briefs import fingerprint  # noqa: E402
from backend.service.publications import publication, Publication  # noqa: E402
from backend.service.model_client import ModelError, model_usage  # noqa: E402
from backend.service.identity import now  # noqa: E402
from backend.app.catalog import MSK, verification, parse_time  # noqa: E402
from backend.app.collector import SourceSpec  # noqa: E402


def check(db, config):
    at = now()
    start = (at.astimezone(MSK) + timedelta(days=7)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    end = start + timedelta(hours=2)
    agenda = (
        "Обсуждение искусственного интеллекта, внедрения моделей и оценки качества."
    )
    text = (
        f"ТЕСТ · Митап по ИИ. Начало {start.isoformat()}, окончание {end.isoformat()}. "
        f"Москва, улица Тестовая, 1. Регистрация открыта. {agenda}"
    )
    began = time.monotonic()
    events = ModelGateway(config, db).extract(
        text, SourceSpec(url="https://example.org/nvidia-test", official=True), at
    )
    if (
        len(events) != 1
        or (not events[0].start or parse_time(events[0].start) != start)
        or (not events[0].end or parse_time(events[0].end) != end)
    ):
        raise ValueError("Извлечённые даты не совпали с тестовым анонсом")
    event = events[0]
    if event.status != "pending":
        raise ValueError("Модель не должна подтверждать карточку")
    event = event.model_copy(update={"status": "active", "description": agenda})
    if verification(event)[0] != "verified":
        raise ValueError("Карточка не прошла проверку")
    print("Извлечение проверено", flush=True)
    brief = generate_briefs(config, [event], db).get(event.id)
    if not brief:
        raise ValueError("Описание не прошло проверку по источнику")
    db.setting(
        "ai-summary:" + event.id, {**brief, "fingerprint": fingerprint(config, event)}
    )
    config = config.model_copy(update={"catalog_year": start.year})
    result = publication(
        config,
        db,
        [event],
        Publication(
            service="local", start=start.date(), end=start.date(), ids=[event.id]
        ),
        at,
    )
    if result["summaryCount"] != 1:
        raise ValueError("ИИ-описание не попало в публикацию")
    print(
        json.dumps(
            {
                "seconds": round(time.monotonic() - began, 1),
                "description": brief["text"],
                "publication": result["parts"],
                "usage": model_usage(db, config),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def profile_config(profile):
    file = "model.env" if profile == "openrouter" else "nvidia.env"
    values = dotenv_values(ROOT / "backend/data" / file)
    key = values.get("MODEL_API_KEY") or values.get("NVIDIA_API_KEY")
    if not key:
        raise ValueError(f"Нет ключа для {profile}. Настройте backend/data/{file}")
    if profile == "openrouter":
        name = values.get("MODEL_NAME", "openrouter/free")
        return Config(
            model_provider="openai",
            model_url="https://openrouter.ai/api/v1",
            model_name=name,
            model_api_key=key,
            model_enabled=True,
            model_free_only=True,
            model_monthly_request_limit=2,
            model_timeout_seconds=120,
        )
    return Config(
        model_provider="nvidia",
        model_url="https://integrate.api.nvidia.com/v1",
        model_name="nvidia/nemotron-3-ultra-550b-a55b",
        model_api_key=key,
        model_enabled=True,
        model_timeout_seconds=120,
        model_monthly_request_limit=2,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Проверка извлечения, описания и публикации на выбранной модели"
    )
    parser.add_argument("--profile", choices=["nvidia", "openrouter"], default="nvidia")
    profile = parser.parse_args().profile
    try:
        cfg = profile_config(profile)
    except ValueError:
        raise SystemExit(
            f"Профиль {profile} не настроен. Проверьте локальный файл с ключом и идентификатором бесплатной модели."
        )
    print("Проверка профиля", profile, "·", cfg.model_name, flush=True)
    with tempfile.TemporaryDirectory() as folder:
        db = Storage("sqlite:///" + folder + "/probe.db")
        try:
            migrate(db)
            check(db, cfg)
        except (ModelError, ValueError) as exc:
            raise SystemExit(str(exc))
        finally:
            db.close()
