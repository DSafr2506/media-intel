#!/usr/bin/env python3
"""Save an OpenRouter key without putting it in shell history or process arguments."""

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from dotenv import dotenv_values


def configure(path, key, model):
    if not re.fullmatch(r"sk-or-v1-[0-9a-f]{64}", key):
        raise ValueError("Неверный формат API-ключа OpenRouter")
    if not re.fullmatch(r"[A-Za-z0-9._:/-]+", model) or "/" not in model:
        raise ValueError("Нужен идентификатор модели, например qwen/qwen3.7-plus")
    values = dotenv_values(path) if path.exists() else {}
    values.update(
        MODEL_PROVIDER="openai",
        MODEL_URL="https://openrouter.ai/api/v1",
        MODEL_NAME=model,
        MODEL_API_KEY=key,
        MODEL_ENABLED="false",
        MODEL_FREE_ONLY="true"
        if model == "openrouter/free" or model.endswith(":free")
        else "false",
        MODEL_MONTHLY_REQUEST_LIMIT="100",
    )
    values.setdefault("MODEL_TEXT_CHARS", "12000")
    values.setdefault("MODEL_MAX_OUTPUT_TOKENS", "3000")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            os.fchmod(file.fileno(), 0o600)
            for name, value in values.items():
                if value is not None:
                    file.write(f"{name}={json.dumps(value, ensure_ascii=False)}\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description="Настройка OpenRouter со скрытым вводом ключа; без API-запросов"
    )
    parser.add_argument("--model", default="openrouter/free")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error(
            "Запустите команду в интерактивном терминале; ключ не передаётся аргументом"
        )
    path = Path(__file__).resolve().parents[1] / "backend/data/model.env"
    try:
        key = getpass.getpass("API-ключ OpenRouter (ввод скрыт): ").strip()
        configure(path, key, args.model)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Не удалось сохранить настройки: {exc}\n")
    except (EOFError, KeyboardInterrupt):
        parser.exit(1, "\nНастройка отменена.\n")
    print(f"Настройки сохранены: {path}")
    print("Автоматические вызовы отключены. Месячный лимит: 100 попыток на команду.")
    print("Ключ не проверен у провайдера; платные запросы не выполнялись.")


if __name__ == "__main__":
    main()
