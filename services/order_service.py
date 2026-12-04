"""Order persistence operations used by the API layer."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from .validation import validate_order_update


def update_order(conn, order_id: int, payload: Mapping[str, Any]) -> None:
    """Validate and persist an order update in the caller's transaction."""
    normalized = validate_order_update(payload)
    if not conn.execute("SELECT 1 FROM orders WHERE order_id=?", (order_id,)).fetchone():
        raise LookupError("Заказ не найден")
    client_id = normalized["client_id"]
    if client_id and not conn.execute("SELECT 1 FROM clients WHERE client_id=?", (client_id,)).fetchone():
        raise ValueError("Выбранный клиент не найден")

    conn.execute(
        "UPDATE orders SET name=?, order_date=?, status=?, client_id=?, contract_number=?, contract_date=?, delivery_city=?, packing=? WHERE order_id=?",
        (normalized["name"], normalized["order_date"], normalized["status"], client_id,
         normalized["contract_number"], normalized["contract_date"], normalized["delivery_city"],
         normalized["packing"], order_id),
    )
    for item in normalized["items"]:
        conn.execute(
            """UPDATE order_items SET product_name=?, russian_name=?, quantity=?, unit_price_usd=?,
               total_price_usd=?, unit_weight_kg=?, total_weight_kg=?, tnved_code=?, oktru_code=?
               WHERE order_item_id=? AND order_id=?""",
            (item["product_name"], item["russian_name"], item["quantity"], item["unit_price_usd"],
             item["total_price_usd"], item["unit_weight_kg"], item["total_weight_kg"],
             item["tnved_code"], item["oktru_code"], item["order_item_id"], order_id),
        )
    conn.execute("DELETE FROM order_tasks WHERE order_id=?", (order_id,))
    for task in normalized["tasks"]:
        conn.execute(
            "INSERT INTO order_tasks (order_id,title,is_completed,completed_at) VALUES (?,?,?,?)",
            (order_id, task["title"], int(task["is_completed"]), datetime.now().isoformat() if task["is_completed"] else None),
        )
    conn.execute(
        "UPDATE orders SET total_price_usd=(SELECT COALESCE(SUM(total_price_usd),0) FROM order_items WHERE order_id=?) WHERE order_id=?",
        (order_id, order_id),
    )
