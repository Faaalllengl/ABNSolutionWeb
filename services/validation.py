"""Validation rules shared by the HTTP API and tests."""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import Any, Mapping


class ValidationError(ValueError):
    """A user-correctable validation error."""


ALLOWED_ORDER_STATUSES = {"in_progress", "completed", "needs_attention"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def require_text(payload: Mapping[str, Any], field: str, *, label: str | None = None) -> str:
    value = str(payload.get(field, "") or "").strip()
    if not value:
        raise ValidationError(f"Поле «{label or field}» обязательно")
    return value


def optional_text(payload: Mapping[str, Any], field: str, default: str = "") -> str:
    value = payload.get(field, default)
    return str(value if value is not None else "").strip()


def finite_number(value: Any, field: str, *, minimum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"Поле «{field}» должно быть числом") from None
    if not math.isfinite(number):
        raise ValidationError(f"Поле «{field}» должно быть конечным числом")
    if minimum is not None and number < minimum:
        raise ValidationError(f"Поле «{field}» должно быть не меньше {minimum}")
    return number


def optional_number(value: Any, field: str, *, minimum: float = 0) -> float | None:
    if value in (None, ""):
        return None
    return finite_number(value, field, minimum=minimum)


def validate_iso_date(value: Any, field: str, *, required: bool = False) -> str | None:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValidationError(f"Поле «{field}» обязательно")
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"Поле «{field}» должно быть датой в формате ГГГГ-ММ-ДД") from None
    return text


def validate_order_update(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValidationError("Ожидался JSON-объект заказа")
    status = optional_text(payload, "status", "in_progress")
    if status not in ALLOWED_ORDER_STATUSES:
        raise ValidationError("Недопустимый статус заказа")
    client_id = payload.get("client_id") or None
    if client_id is not None:
        try:
            client_id = int(client_id)
        except (TypeError, ValueError):
            raise ValidationError("Клиент указан некорректно") from None
        if client_id <= 0:
            raise ValidationError("Клиент указан некорректно")

    items = payload.get("items", [])
    tasks = payload.get("tasks", [])
    if not isinstance(items, list) or not isinstance(tasks, list):
        raise ValidationError("Позиции и задачи должны быть массивами")

    normalized_items = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            raise ValidationError(f"Позиция №{index} имеет неверный формат")
        try:
            item_id = int(item.get("order_item_id"))
        except (TypeError, ValueError):
            raise ValidationError(f"Позиция №{index} не содержит корректный идентификатор") from None
        quantity = finite_number(item.get("quantity"), f"Количество позиции №{index}", minimum=0.000001)
        unit_price = finite_number(item.get("unit_price_usd"), f"Цена позиции №{index}", minimum=0)
        unit_weight = optional_number(item.get("unit_weight_kg"), f"Вес позиции №{index}")
        total_price = round(quantity * unit_price, 2)
        normalized_items.append({
            "order_item_id": item_id,
            "product_name": optional_text(item, "product_name"),
            "russian_name": optional_text(item, "russian_name") or None,
            "quantity": quantity,
            "unit_price_usd": unit_price,
            "total_price_usd": total_price,
            "unit_weight_kg": unit_weight,
            "total_weight_kg": round(quantity * unit_weight, 3) if unit_weight is not None else None,
            "tnved_code": optional_text(item, "tnved_code") or None,
            "oktru_code": optional_text(item, "oktru_code") or None,
        })

    normalized_tasks = []
    for index, task in enumerate(tasks, 1):
        if not isinstance(task, Mapping):
            raise ValidationError(f"Задача №{index} имеет неверный формат")
        title = optional_text(task, "title")
        if title:
            normalized_tasks.append({"title": title, "is_completed": bool(task.get("is_completed"))})

    return {
        "name": require_text(payload, "name", label="Название"),
        "order_date": validate_iso_date(payload.get("order_date"), "Дата заказа"),
        "status": status,
        "client_id": client_id,
        "contract_number": optional_text(payload, "contract_number") or None,
        "contract_date": validate_iso_date(payload.get("contract_date"), "Дата контракта"),
        "delivery_city": optional_text(payload, "delivery_city") or "Уральск",
        "packing": optional_text(payload, "packing") or "Коробка",
        "items": normalized_items,
        "tasks": normalized_tasks,
    }


def validate_part_update(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValidationError("Ожидался JSON-объект детали")
    article = require_text(payload, "article", label="Артикул")
    original_name = require_text(payload, "original_name", label="Английское название")
    return {
        "article": article,
        "original_name": original_name,
        "russian_name": optional_text(payload, "russian_name") or None,
        "unit_weight_kg": optional_number(payload.get("unit_weight_kg"), "Вес, кг"),
        "tnved_code": optional_text(payload, "tnved_code") or None,
        "oktru_code": optional_text(payload, "oktru_code") or None,
        "is_unconfirmed": int(bool(payload.get("is_unconfirmed"))),
    }


def validate_upload(filename: str, content_length: int, *, extension: str) -> None:
    if not filename or Path(filename).suffix.lower() != extension:
        raise ValidationError(f"Ожидается файл формата {extension}")
    if content_length < 0 or content_length > MAX_UPLOAD_BYTES:
        raise ValidationError(f"Размер файла не должен превышать {MAX_UPLOAD_BYTES // (1024 * 1024)} МБ")
