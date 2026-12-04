"""Part catalogue persistence operations used by the API layer."""

from __future__ import annotations

from typing import Any, Mapping

from .validation import validate_part_update


def update_part(conn, part_id: int, payload: Mapping[str, Any]) -> None:
    values = validate_part_update(payload)
    if not conn.execute("SELECT 1 FROM parts WHERE part_id=?", (part_id,)).fetchone():
        raise LookupError("Деталь не найдена")
    conn.execute(
        "UPDATE parts SET article=?, original_name=?, russian_name=?, unit_weight_kg=?, tnved_code=?, oktru_code=?, is_unconfirmed=? WHERE part_id=?",
        (values["article"], values["original_name"], values["russian_name"], values["unit_weight_kg"],
         values["tnved_code"], values["oktru_code"], values["is_unconfirmed"], part_id),
    )
