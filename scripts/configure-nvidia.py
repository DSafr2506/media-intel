#!/usr/bin/env python3
"""Configure NVIDIA without changing the active model or exposing its API key."""

import getpass
import json
import os
from pathlib import Path
import tempfile
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def configure(key):
    if not key.startswith("nvapi-") or len(key) < 20 or any(c.isspace() for c in key):
        raise ValueError("Неверный формат ключа NVIDIA")
    path = ROOT / "backend/data/nvidia.env"
    values = {
        "MODEL_PROVIDER": "nvidia",
        "MODEL_URL": "https://integrate.api.nvidia.com/v1",
        "MODEL_NAME": "nvidia/nemotron-3-ultra-550b-a55b",
        "MODEL_API_KEY": key,
        "MODEL_ENABLED": "false",
        "MODEL_FREE_ONLY": "false",
        "MODEL_MONTHLY_REQUEST_LIMIT": "500",
        "MODEL_MAX_OUTPUT_TOKENS": "3000",
        "MODEL_TEXT_CHARS": "12000",
        "MODEL_TIMEOUT_SECONDS": "120",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, delete=False
        ) as file:
            name = file.name
            os.fchmod(file.fileno(), 0o600)
            for k, v in values.items():
                file.write(k + "=" + json.dumps(v) + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


if __name__ == "__main__":
    try:
        existing = dotenv_values(ROOT / "backend/data/nvidia.env")
        key = (
            os.getenv("NVIDIA_API_KEY")
            or existing.get("NVIDIA_API_KEY")
            or getpass.getpass("Ключ NVIDIA (ввод скрыт): ")
        )
        configure(key.strip())
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
    print("Сохранён backend/data/nvidia.env. Активная модель сервиса не изменена.")
    print("Проверка — backend/.venv/bin/python scripts/check-nvidia.py")
