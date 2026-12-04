from __future__ import annotations

import copy
import email.policy
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import time
import zipfile
import uuid
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
import pdfplumber
from docx import Document
from docx.shared import Pt

from api.request import MAX_JSON_BODY_BYTES, query_params, read_json_body, request_path
from services.order_service import update_order
from services.part_service import update_part
from services.validation import MAX_UPLOAD_BYTES, ValidationError, validate_upload


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "abn_solution.db"
SUPPLIER_NAME = "Great Plains"
SUPPLIER_DIR = ROOT / SUPPLIER_NAME
HTML_PATH = ROOT / "index.html"
BASE_UPDATE_DIR = ROOT / "BaseUpdate"
IDENTIFICATION_ACTS_DIR = ROOT / "IdentificationActs"
CLIENTS_BASE_DIR = ROOT / "ClientsBase"
CLIENTS_FILE = CLIENTS_BASE_DIR / "clients.json"
DOCK_GENERATOR_DIR = ROOT / "DockGeneratorModule"
BASE_HEADERS = ["Артикул", "Английское название", "Русское название", "Вес, кг", "ТН ВЭД", "ОКТРУ"]
TRANSLATION_DICTIONARY = ROOT / "TranslationModule" / "Great_Plains_translation_dictionary.md"
TRANSLATION_CACHE = {}
DOCUMENT_TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"
MAX_DOCUMENT_UPLOAD_BYTES = MAX_UPLOAD_BYTES
MAX_DATA_IMPORT_BYTES = MAX_UPLOAD_BYTES
MAX_DATABASE_IMPORT_BYTES = 512 * 1024 * 1024  # No database import endpoint is currently exposed.
MAX_TRANSLATION_ITEMS = 20
TRANSLATION_REQUEST_TIMEOUT_SECONDS = 12
TRANSLATION_OPERATION_TIMEOUT_SECONDS = 60
REQUEST_READ_CHUNK_BYTES = 64 * 1024
PUBLIC_STATIC_FILES = {
    "index.html", "base.html", "order.html", "identification-acts.html",
    "styles.css", "app.js", "base.js", "order.js",
    "identification-acts.js", "navigation.js",
}


class MultipartPart:
    def __init__(self, filename, value):
        self.filename = filename
        self.value = value.decode("utf-8", errors="replace")
        self.file = BytesIO(value)


class MultipartForm:
    def __init__(self, fields):
        self.fields = fields

    def __contains__(self, name):
        return name in self.fields

    def __getitem__(self, name):
        values = self.fields.get(name, [])
        return values[0] if values else None

    def getfirst(self, name, default=None):
        value = self[name]
        return value.value if value is not None else default


def validate_upload_content(filename, content, allowed_extensions):
    extension = Path(filename).suffix.lower()
    if extension not in allowed_extensions:
        raise ValidationError("Недопустимое расширение файла")
    validate_upload(filename, len(content), extension=extension)

    signatures = {
        ".pdf": lambda data: data.startswith(b"%PDF-"),
        ".jpg": lambda data: data.startswith(b"\xff\xd8\xff"),
        ".jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
        ".png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
        ".doc": lambda data: data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")),
        ".xls": lambda data: data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")),
    }
    if extension in signatures and not signatures[extension](content):
        raise ValidationError("Содержимое файла не соответствует расширению")
    if extension in {".docx", ".xlsx"}:
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                names = set(archive.namelist())
                required = "word/document.xml" if extension == ".docx" else "xl/workbook.xml"
                if "[Content_Types].xml" not in names or required not in names:
                    raise ValidationError("Содержимое файла не соответствует расширению")
                if len(names) > 5000 or sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                    raise ValidationError("Архив документа слишком велик")
                if archive.testzip() is not None:
                    raise ValidationError("Архив документа повреждён")
        except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
            raise ValidationError("Файл не является корректным документом Office") from error
def load_local_env():
    values = {}
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def load_translation_settings():
    env = load_local_env()
    dictionary = TRANSLATION_DICTIONARY.read_text(encoding="utf-8") if TRANSLATION_DICTIONARY.is_file() else ""
    return {
        "api_key": env.get("GEMINI_API_KEY", ""),
        "model": env.get("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        "dictionary": dictionary,
    }


def translate_part_name(original_name, settings=None, timeout=TRANSLATION_REQUEST_TIMEOUT_SECONDS):
    original_name = clean_cell(original_name)
    if not original_name:
        return ""
    if original_name in TRANSLATION_CACHE:
        return TRANSLATION_CACHE[original_name]
    settings = settings or load_translation_settings()
    api_key = settings["api_key"]
    if not api_key:
        return ""
    prompt = ("Ты переводишь технические названия запчастей Great Plains с английского на русский. "
              "Используй терминологию из словаря. Верни только одно краткое русское название "
              "запчасти, без кавычек, пояснений и вариантов перевода.\n\nСЛОВАРЬ:\n" + settings["dictionary"] +
              "\n\nАНГЛИЙСКОЕ НАЗВАНИЕ:\n" + original_name)
    model = settings["model"]
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model, safe='.-')}:generateContent?key={urllib.parse.quote(api_key)}"
    request = urllib.request.Request(endpoint, data=json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 120},
    }, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        translated = clean_cell(payload["candidates"][0]["content"]["parts"][0]["text"]).strip(" \t\r\n\"'")
        TRANSLATION_CACHE[original_name] = translated
        return translated
    except (urllib.error.HTTPError, urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError, TimeoutError) as error:
        print(f"Gemini translation skipped for {original_name!r}: {error}")
        return ""


def translate_order_items(conn, order_id):
    items = [dict(row) for row in conn.execute("""SELECT oi.*,
        (SELECT GROUP_CONCAT(a.name, ' · ') FROM identification_act_parts ap
         JOIN identification_acts a ON a.act_id=ap.act_id WHERE ap.part_id=oi.part_id) identification_act_names
        FROM order_items oi WHERE oi.order_id=? ORDER BY oi.line_number""", (order_id,))]
    pending = [item for item in items if not clean_cell(item.get("russian_name"))]
    if len(pending) > MAX_TRANSLATION_ITEMS:
        raise ValueError(f"За один запуск можно перевести не более {MAX_TRANSLATION_ITEMS} позиций. Разделите заказ и повторите.")
    if not pending:
        return {"translated": 0, "failed": 0, "timed_out": False, "items": items}

    deadline = time.monotonic() + TRANSLATION_OPERATION_TIMEOUT_SECONDS
    settings = load_translation_settings()
    translated_count = 0
    failed_count = 0
    timed_out = False
    for index, item in enumerate(pending):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            failed_count += len(pending) - index
            timed_out = True
            break
        translated = translate_part_name(
            item.get("product_name", ""), settings,
            timeout=min(TRANSLATION_REQUEST_TIMEOUT_SECONDS, remaining),
        )
        expired = time.monotonic() >= deadline
        if not translated:
            failed_count += 1
            if expired:
                failed_count += len(pending) - index - 1
                timed_out = True
                break
            continue
        conn.execute("UPDATE order_items SET russian_name=? WHERE order_item_id=? AND order_id=?", (translated, item["order_item_id"], order_id))
        if item.get("part_id"):
            conn.execute("UPDATE parts SET russian_name=? WHERE part_id=? AND COALESCE(trim(russian_name), '')=''", (translated, item["part_id"]))
        item["russian_name"] = translated
        translated_count += 1
        if expired:
            failed_count += len(pending) - index - 1
            timed_out = True
            break
    return {
        "translated": translated_count,
        "failed": failed_count,
        "timed_out": timed_out,
        "items": items,
    }


def db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def load_clients_file():
    if not CLIENTS_FILE.is_file():
        return []
    try:
        payload = json.loads(CLIENTS_FILE.read_text(encoding="utf-8"))
        return payload if isinstance(payload, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def seed_clients(conn):
    for client in load_clients_file():
        required = ("client_key", "name_ru", "name_en", "address_ru", "address_en", "bin_ru", "bin_en", "bank_ru", "bank_en")
        if any(not clean_cell(client.get(field)) for field in required):
            continue
        conn.execute("""
            INSERT INTO clients (client_key, name_ru, name_en, address_ru, address_en, bin_ru, bin_en, bank_ru, bank_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(client_key) DO UPDATE SET
                name_ru=excluded.name_ru, name_en=excluded.name_en,
                address_ru=excluded.address_ru, address_en=excluded.address_en,
                bin_ru=excluded.bin_ru, bin_en=excluded.bin_en,
                bank_ru=excluded.bank_ru, bank_en=excluded.bank_en
        """, tuple(client[field] for field in required))


def ensure_schema():
    SUPPLIER_DIR.mkdir(exist_ok=True)
    CLIENTS_BASE_DIR.mkdir(exist_ok=True)
    IDENTIFICATION_ACTS_DIR.mkdir(exist_ok=True)
    with db_connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS identification_acts (
            act_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS identification_act_parts (
            act_id INTEGER NOT NULL REFERENCES identification_acts(act_id) ON DELETE CASCADE,
            part_id INTEGER NOT NULL REFERENCES parts(part_id),
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (act_id, part_id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_identification_act_parts_part ON identification_act_parts(part_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS clients (
            client_id INTEGER PRIMARY KEY,
            client_key TEXT NOT NULL UNIQUE,
            name_ru TEXT NOT NULL,
            name_en TEXT NOT NULL,
            address_ru TEXT NOT NULL,
            address_en TEXT NOT NULL,
            bin_ru TEXT NOT NULL,
            bin_en TEXT NOT NULL,
            bank_ru TEXT NOT NULL,
            bank_en TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        seed_clients(conn)
        conn.execute("INSERT OR IGNORE INTO suppliers (name, folder_path) VALUES (?, ?)", (SUPPLIER_NAME, str(SUPPLIER_DIR)))
        conn.execute("UPDATE suppliers SET folder_path=? WHERE name=? AND (folder_path IS NULL OR trim(folder_path)='')", (str(SUPPLIER_DIR), SUPPLIER_NAME))
        order_columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
        order_defaults = {
            "client_id": "INTEGER REFERENCES clients(client_id)",
            "contract_number": "TEXT",
            "contract_date": "TEXT",
            "delivery_city": "TEXT NOT NULL DEFAULT 'Уральск'",
            "packing": "TEXT NOT NULL DEFAULT 'Коробка'",
        }
        for column, definition in order_defaults.items():
            if column not in order_columns:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
        for column in ("status", "accountant_exported_at", "lawyer_exported_at"):
            if column in order_columns:
                conn.execute(f"ALTER TABLE orders DROP COLUMN {column}")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(order_items)")}
        item_info = {row[1]: row for row in conn.execute("PRAGMA table_info(order_items)")}
        needs_rebuild = any(item_info.get(column, (None, None, None, 0))[3] for column in ("unit_weight_kg", "total_weight_kg", "tnved_code"))
        if needs_rebuild:
            conn.execute("ALTER TABLE order_items RENAME TO order_items_legacy")
            conn.execute("""CREATE TABLE order_items (
                order_item_id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
                line_number INTEGER NOT NULL,
                part_id INTEGER REFERENCES parts(part_id),
                product_name TEXT NOT NULL,
                article TEXT NOT NULL,
                quantity NUMERIC NOT NULL CHECK (quantity > 0),
                unit_price_usd NUMERIC NOT NULL CHECK (unit_price_usd >= 0),
                total_price_usd NUMERIC NOT NULL CHECK (total_price_usd >= 0),
                unit_weight_kg NUMERIC CHECK (unit_weight_kg IS NULL OR unit_weight_kg >= 0),
                total_weight_kg NUMERIC CHECK (total_weight_kg IS NULL OR total_weight_kg >= 0),
                tnved_code TEXT,
                oktru_code TEXT,
                russian_name TEXT,
                UNIQUE(order_id, line_number)
            )""")
            legacy_columns = "order_item_id,order_id,line_number,part_id,product_name,article,quantity,unit_price_usd,total_price_usd,unit_weight_kg,total_weight_kg,tnved_code,oktru_code"
            conn.execute(f"INSERT INTO order_items ({legacy_columns}) SELECT {legacy_columns} FROM order_items_legacy")
            conn.execute("DROP TABLE order_items_legacy")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_order_items_article ON order_items(article)")
        for column in ("russian_name",):
            if column not in columns and not needs_rebuild:
                conn.execute(f"ALTER TABLE order_items ADD COLUMN {column} TEXT")
        current_item_columns = {row[1] for row in conn.execute("PRAGMA table_info(order_items)")}
        if "identification_target" not in current_item_columns:
            conn.execute("ALTER TABLE order_items ADD COLUMN identification_target INTEGER NOT NULL DEFAULT 0")
        part_columns = {row[1] for row in conn.execute("PRAGMA table_info(parts)")}
        if "requires_identification_act" not in part_columns:
            conn.execute("ALTER TABLE parts ADD COLUMN requires_identification_act INTEGER NOT NULL DEFAULT 0 CHECK (requires_identification_act IN (0, 1))")
        conn.execute("""
            INSERT INTO parts (supplier_id, article, original_name, russian_name, unit_weight_kg, tnved_code, oktru_code, is_unconfirmed)
            SELECT s.supplier_id, oi.article, MAX(NULLIF(oi.product_name, '')), MAX(NULLIF(oi.russian_name, '')),
                   MAX(oi.unit_weight_kg), MAX(NULLIF(oi.tnved_code, '')), MAX(NULLIF(oi.oktru_code, '')), 1
            FROM order_items oi
            JOIN orders o ON o.order_id = oi.order_id
            JOIN suppliers s ON s.supplier_id = o.supplier_id
            WHERE NOT EXISTS (SELECT 1 FROM parts p WHERE upper(trim(p.article)) = upper(trim(oi.article)))
              AND trim(oi.article) <> ''
            GROUP BY s.supplier_id, oi.article
        """)
        conn.execute("""
            UPDATE order_items
            SET part_id = (SELECT p.part_id FROM parts p WHERE upper(trim(p.article)) = upper(trim(order_items.article)))
            WHERE part_id IS NULL
              AND EXISTS (SELECT 1 FROM parts p WHERE upper(trim(p.article)) = upper(trim(order_items.article)))
        """)
        conn.execute("""
            UPDATE parts SET requires_identification_act=1
            WHERE EXISTS (SELECT 1 FROM order_items oi WHERE oi.part_id=parts.part_id AND oi.identification_target=1)
        """)
        conn.execute("UPDATE order_items SET identification_target=0 WHERE identification_target=1")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id)")
        conn.commit()


def parse_money(value: str) -> float:
    return float(value.replace(",", "").strip())


def parse_pdf(pdf_path: Path):
    rows = []
    pattern = re.compile(
        r"^\s*([A-Z0-9][A-Z0-9-]*)\s+(.+?)\s+0\s+(\d+(?:\.\d+)?)\s+\d+\s+EA\s+"
        r"[\d,.]+\s+US\s+[\d,.]+\s+US\s+([\d,.]+)\s+US\s+[\d,.]+\s+US\s*$"
    )
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text(x_tolerance=2, y_tolerance=3) or ""
            for line in text.splitlines():
                match = pattern.match(line)
                if not match:
                    continue
                article, description, quantity, net_price = match.groups()
                rows.append({
                    "article": article.strip(),
                    "description": description.strip(),
                    "quantity": float(quantity),
                    "source_price": round(parse_money(net_price), 2),
                })
    if not rows:
        raise ValueError("В PDF не найдены строки таблицы Great Plains")
    return rows


def enrich_rows(rows, conn):
    result = []
    for row in rows:
        part = conn.execute(
            "SELECT * FROM parts WHERE upper(trim(article)) = upper(trim(?))",
            (row["article"],),
        ).fetchone()
        price = round(row["source_price"] * 1.2, 2)
        item = {**row, "unit_price_usd": price, "matched": bool(part)}
        if part:
            item.update({
                "part_id": part["part_id"],
                "russian_name": part["russian_name"] or "",
                "unit_weight_kg": part["unit_weight_kg"] if part["unit_weight_kg"] is not None else "",
                "tnved_code": part["tnved_code"] or "",
                "oktru_code": part["oktru_code"] or "",
            })
        else:
            item.update({"part_id": None, "russian_name": "", "unit_weight_kg": "", "tnved_code": "", "oktru_code": ""})
        item["total_price_usd"] = round(price * row["quantity"], 2)
        item["total_weight_kg"] = round(float(item["unit_weight_kg"] or 0) * row["quantity"], 3)
        result.append(item)
    return result


def clean_cell(value):
    return "" if value is None else str(value).strip()


def multiline_value(value, line_number):
    lines = [line.strip() for line in str(value or "").splitlines() if line.strip()]
    return lines[line_number] if line_number < len(lines) else ""


def article_key(value):
    text = re.sub(r"\s+", "", clean_cell(value))
    if isinstance(value, float) and value.is_integer():
        text = str(int(value))
    elif isinstance(value, int) and not isinstance(value, bool):
        text = str(value)
    return text.upper()


def create_base_update_workbook(rows, prefix):
    BASE_UPDATE_DIR.mkdir(exist_ok=True)
    filename = f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    path = BASE_UPDATE_DIR / filename
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "База запчастей"
    sheet.append(BASE_HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:F{max(1, len(rows) + 1)}"
    widths = [20, 42, 42, 12, 18, 24]
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[chr(64 + index)].width = width
    for row in rows:
        sheet.append([row.get("article", ""), row.get("original_name", ""), row.get("russian_name", ""), row.get("unit_weight_kg", ""), row.get("tnved_code", ""), row.get("oktru_code", "")])
    workbook.save(path)
    return path


def header_key(value):
    return re.sub(r"[^a-zа-я0-9]", "", clean_cell(value).lower())


def import_base_update(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    header_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    aliases = {
        "article": {"артикул", "article", "partnumber", "номер"},
        "original_name": {"английское название", "наименование", "описание", "originalname", "description"},
        "russian_name": {"русское название", "русскоеназвание", "russianname"},
        "unit_weight_kg": {"вескг", "вес", "unitweightkg", "весзаединицу"},
        "tnved_code": {"тнвэд", "тнвэдкод", "кодтнвэд", "tnved", "tnvedcode"},
        "oktru_code": {"октру", "октрукод", "кодоктру", "oktru", "oktrucode"},
    }
    indexes = {}
    for index, value in enumerate(header_row):
        key = header_key(value)
        for field, names in aliases.items():
            if key in {header_key(name) for name in names}:
                indexes[field] = index
                break
    # Старые рабочие книги проекта могли содержать испорченные русские заголовки.
    # Для них сохраняем исторический порядок: артикул, английское, русское,
    # ТН ВЭД, ОКТРУ, вес.
    legacy_order = ("article", "original_name", "russian_name", "tnved_code", "oktru_code", "unit_weight_kg")
    if len(header_row) >= 6:
        for index, field in enumerate(legacy_order):
            indexes.setdefault(field, index)
    if "article" not in indexes:
        raise ValueError("В XLSX не найден столбец «Артикул»")
    rows = []
    for values in sheet.iter_rows(min_row=2, values_only=True):
        article = clean_cell(values[indexes["article"]] if indexes["article"] < len(values) else "")
        if not article:
            continue
        row = {field: clean_cell(values[index] if index < len(values) else "") for field, index in indexes.items()}
        if row.get("unit_weight_kg"):
            try:
                row["unit_weight_kg"] = float(row["unit_weight_kg"].replace(",", "."))
            except ValueError:
                raise ValueError(f"Некорректный вес для артикула {article}")
        row["article"] = article
        rows.append(row)
    return rows


def format_date_ru(value):
    try:
        return datetime.strptime(clean_cell(value), "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return clean_cell(value)


def format_date_ru_contract(value):
    months = (
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    )
    try:
        date = datetime.strptime(clean_cell(value), "%Y-%m-%d")
        return f"«{date.day:02d}» {months[date.month - 1]} {date.year} г."
    except ValueError:
        return clean_cell(value)


def format_date_en(value):
    try:
        date = datetime.strptime(clean_cell(value), "%Y-%m-%d")
        suffix = "th" if 10 < date.day % 100 < 20 else {1: "st", 2: "nd", 3: "rd"}.get(date.day % 10, "th")
        return date.strftime(f"%B {date.day}{suffix}, %Y")
    except ValueError:
        return clean_cell(value)


def format_date_en_contract(value):
    try:
        date = datetime.strptime(clean_cell(value), "%Y-%m-%d")
        return date.strftime("%B %-d, %Y") if __import__("sys").platform != "win32" else date.strftime("%B %#d, %Y")
    except ValueError:
        return clean_cell(value)


def number_words_en(number):
    ones = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
    tens = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
    if number < 20:
        return ones[number]
    if number < 100:
        return tens[number // 10] + (f"-{ones[number % 10]}" if number % 10 else "")
    if number < 1000:
        return f"{ones[number // 100]} hundred" + (f" {number_words_en(number % 100)}" if number % 100 else "")
    for divider, label in ((1_000_000, "million"), (1000, "thousand")):
        if number >= divider:
            return f"{number_words_en(number // divider)} {label}" + (f" {number_words_en(number % divider)}" if number % divider else "")
    return str(number)


def number_words_ru(number):
    ones = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать")
    tens = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто")
    hundreds = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот")
    if number < 20:
        return ones[number]
    if number < 100:
        return tens[number // 10] + (f" {ones[number % 10]}" if number % 10 else "")
    if number < 1000:
        return hundreds[number // 100] + (f" {number_words_ru(number % 100)}" if number % 100 else "")
    for divider, forms in ((1_000_000, ("миллион", "миллиона", "миллионов")), (1000, ("тысяча", "тысячи", "тысяч"))):
        if number >= divider:
            head, rest = divmod(number, divider)
            form = forms[0] if head % 10 == 1 and head % 100 != 11 else forms[1] if 2 <= head % 10 <= 4 and not 12 <= head % 100 <= 14 else forms[2]
            return f"{number_words_ru(head)} {form}" + (f" {number_words_ru(rest)}" if rest else "")
    return str(number)


def money_words(value):
    amount = round(float(value or 0), 2)
    whole = int(amount)
    cents = int(round((amount - whole) * 100))
    return (
        f"{number_words_ru(whole).capitalize()} долларов США {cents:02d} центов",
        f"{number_words_en(whole).capitalize()} US dollars and {number_words_en(cents)} cents.",
    )


def safe_filename(value):
    return re.sub(r"[<>:\"/\\|?*]", "_", clean_cell(value)).strip(" .")


def find_template(pattern):
    matches = sorted(DOCK_GENERATOR_DIR.glob(pattern))
    if not matches:
        raise FileNotFoundError(f"Не найден шаблон {pattern}")
    return matches[0]


def copy_row_style(sheet, source_row, target_row):
    if source_row in sheet.row_dimensions:
        sheet.row_dimensions[target_row].height = sheet.row_dimensions[source_row].height
    for column in range(1, sheet.max_column + 1):
        source = sheet.cell(source_row, column)
        target = sheet.cell(target_row, column)
        if source.has_style:
            target._style = copy.copy(source._style)
        if source.number_format:
            target.number_format = source.number_format


def prepare_item_rows(sheet, item_count, first_row=16, template_capacity=68):
    old_last = first_row + template_capacity - 1
    if item_count > template_capacity:
        extra = item_count - template_capacity
        sheet.insert_rows(first_row + template_capacity, extra)
        for row in range(old_last + 1, old_last + extra + 1):
            copy_row_style(sheet, old_last, row)
        return first_row + item_count
    return old_last + 1


def clear_item_rows(sheet, item_count, first_row=16, template_capacity=68, keep_columns=()):
    last_row = first_row + template_capacity - 1
    for row in range(first_row + item_count, last_row + 1):
        for column in range(1, sheet.max_column + 1):
            if column not in keep_columns:
                sheet.cell(row, column).value = None


def set_cell_text(cell, value):
    cell.value = clean_cell(value)


def preserve_xlsx_drawings(template_path, output_path):
    """Restore template line shapes that openpyxl cannot round-trip."""
    with zipfile.ZipFile(template_path, "r") as source:
        preserved = {
            name: source.read(name)
            for name in source.namelist()
            if name.startswith("xl/drawings/") or name == "xl/worksheets/_rels/sheet1.xml.rels"
        }
    temporary = output_path.with_suffix(".drawing-temp.xlsx")
    with zipfile.ZipFile(output_path, "r") as current, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as rebuilt:
        for item in current.infolist():
            if item.filename in preserved:
                continue
            rebuilt.writestr(item, current.read(item.filename))
        for name, data in preserved.items():
            rebuilt.writestr(name, data)
    temporary.replace(output_path)


def generate_invoice(order, items, client, output_path):
    template = find_template("invoice_template.xlsx")
    workbook = load_workbook(template)
    sheet = workbook.active
    count = len(items)
    for merged in ("A84:F84",):
        if merged in {str(rng) for rng in sheet.merged_cells.ranges}:
            sheet.unmerge_cells(merged)
    total_row = prepare_item_rows(sheet, count)
    clear_item_rows(sheet, count)
    sheet.merge_cells(start_row=total_row, start_column=1, end_row=total_row, end_column=6)
    number = f"GOLMAX {order['contract_number']}"
    date_ru = format_date_ru(order["contract_date"])
    date_en = format_date_en(order["contract_date"])
    city = clean_cell(order["delivery_city"]) or "Уральск"
    russian_delivery = f"DAP г.{city}, Республика Казахстан."
    set_cell_text(sheet["B6"], client["name_ru"])
    set_cell_text(sheet["B7"], client["address_ru"])
    set_cell_text(sheet["B8"], client["bin_ru"])
    set_cell_text(sheet["D6"], client["name_en"])
    set_cell_text(sheet["D7"], client["address_en"])
    set_cell_text(sheet["D8"], client["bin_en"])
    set_cell_text(sheet["D10"], f"ИНВОЙС/INVOICE №{number} от {date_ru}")
    set_cell_text(sheet["B11"], russian_delivery)
    set_cell_text(sheet["D11"], f"к Контракту №{order['contract_number']} от {date_ru} г., между Golmax Inc. и {client['name_ru']}")
    set_cell_text(sheet["D13"], f"to the Contract #{order['contract_number']} dated {date_en}, between Golmax Inc. and {client['name_en']}")
    for index, item in enumerate(items):
        row = 16 + index
        sheet.cell(row, 1).value = index + 1
        sheet.cell(row, 2).value = item.get("russian_name") or item.get("product_name") or ""
        sheet.cell(row, 3).value = item.get("article") or ""
        sheet.cell(row, 4).value = item.get("tnved_code") or ""
        sheet.cell(row, 5).value = float(item.get("quantity") or 0)
        sheet.cell(row, 6).value = round(float(item.get("unit_price_usd") or 0), 2)
        sheet.cell(row, 7).value = f"=E{row}*F{row}"
    sheet.cell(total_row, 1).value = "Итого стоимость DAP Казахстан, " + city
    sheet.cell(total_row, 7).value = f"=SUM(G16:G{total_row - 1})"
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    workbook.save(output_path)
    preserve_xlsx_drawings(template, output_path)


def generate_packing_list(order, items, client, output_path):
    template = find_template("packing_list_template.xlsx")
    workbook = load_workbook(template)
    sheet = workbook.active
    for merged in ("D16:D83", "A84:F84", "A85:G85"):
        if merged in {str(rng) for rng in sheet.merged_cells.ranges}:
            sheet.unmerge_cells(merged)
    count = len(items)
    total_row = prepare_item_rows(sheet, count)
    clear_item_rows(sheet, count, keep_columns=(4,))
    gross_row = total_row + 1
    sheet.merge_cells(start_row=16, start_column=4, end_row=total_row - 1, end_column=4)
    sheet.merge_cells(start_row=total_row, start_column=1, end_row=total_row, end_column=6)
    sheet.merge_cells(start_row=gross_row, start_column=1, end_row=gross_row, end_column=7)
    number = f"GOLMAX {order['contract_number']}"
    date_ru = format_date_ru(order["contract_date"])
    date_en = format_date_en(order["contract_date"])
    city = clean_cell(order["delivery_city"]) or "Уральск"
    set_cell_text(sheet["B6"], client["name_ru"])
    set_cell_text(sheet["B7"], client["address_ru"])
    set_cell_text(sheet["B8"], client["bin_ru"])
    set_cell_text(sheet["C6"], client["name_en"])
    set_cell_text(sheet["C7"], client["address_en"])
    set_cell_text(sheet["C8"], client["bin_en"])
    set_cell_text(sheet["C10"], f"УПАКОВОЧНЫЙ ЛИСТ/PACKING LIST №{number} от {date_ru}")
    set_cell_text(sheet["B11"], f"DAP г.{city}, Республика Казахстан.")
    set_cell_text(sheet["C11"], f"к Контракту №{order['contract_number']} от {date_ru} г., между Golmax Inc. и {client['name_ru']}")
    set_cell_text(sheet["C13"], f"to the Contract #{order['contract_number']} dated {date_en}, between Golmax Inc. and {client['name_en']}")
    sheet["D16"].value = clean_cell(order["packing"]) or "Коробка"
    for index, item in enumerate(items):
        row = 16 + index
        sheet.cell(row, 1).value = index + 1
        sheet.cell(row, 2).value = item.get("russian_name") or item.get("product_name") or ""
        sheet.cell(row, 3).value = item.get("tnved_code") or ""
        sheet.cell(row, 5).value = float(item.get("quantity") or 0)
        weight = item.get("unit_weight_kg")
        sheet.cell(row, 6).value = weight if weight not in (None, "") else None
        sheet.cell(row, 7).value = f"=E{row}*F{row}"
    sheet.cell(total_row, 1).value = "Вес нетто, кг. / Net weight, kg:"
    sheet.cell(total_row, 7).value = f"=SUM(G16:G{total_row - 1})"
    sheet.cell(gross_row, 1).value = "Вес брутто, кг. / Gross weight, kg: не указан"
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    workbook.save(output_path)
    preserve_xlsx_drawings(template, output_path)


def replace_docx_text(document, replacements):
    def replace_paragraph(paragraph):
        runs = paragraph.runs
        if not runs:
            return
        original = "".join(run.text or "" for run in runs)
        updated = original
        for old, new in sorted(replacements.items(), key=lambda pair: len(pair[0]), reverse=True):
            updated = updated.replace(old, new)
        if updated != original:
            runs[0].text = updated
            for run in runs[1:]:
                run.text = ""

    def visit_table(table):
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    replace_paragraph(paragraph)
                for nested in cell.tables:
                    visit_table(nested)

    for paragraph in document.paragraphs:
        replace_paragraph(paragraph)
    for table in document.tables:
        visit_table(table)
    for section in document.sections:
        for story in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            for paragraph in story.paragraphs:
                replace_paragraph(paragraph)
            for table in story.tables:
                visit_table(table)


def compact_contract_header(cell):
    """Keep the English contract header date on one line in the template."""
    for paragraph in cell.paragraphs:
        if "CONTRACT" in paragraph.text or "September" in paragraph.text or "January" in paragraph.text:
            paragraph.paragraph_format.keep_together = True
            for run in paragraph.runs:
                run.font.size = Pt(9)


def set_docx_cell_text(cell, value):
    paragraph = cell.paragraphs[0]
    if not paragraph.runs:
        paragraph.add_run()
    paragraph.runs[0].text = str(value)
    for run in paragraph.runs[1:]:
        run.text = ""
    for extra in cell.paragraphs[1:]:
        for run in extra.runs:
            run.text = ""


def generate_contract(order, items, client, output_path):
    document = Document(find_template("contract_template.docx"))
    total = round(sum(float(item.get("total_price_usd") or 0) for item in items), 2)
    total_ru, total_en = money_words(total)
    date_ru = format_date_ru(order["contract_date"])
    date_ru_header = format_date_ru_contract(order["contract_date"])
    date_en = format_date_en(order["contract_date"])
    date_en_header = format_date_en_contract(order["contract_date"])
    city = clean_cell(order["delivery_city"]) or "Уральск"
    replacements = {
        "{{CONTRACT_NUMBER}}": clean_cell(order["contract_number"]),
        "{{CONTRACT_DATE_RU}}": date_ru,
        "{{CONTRACT_DATE_RU_HEADER}}": date_ru_header,
        "{{CONTRACT_DATE_EN_HEADER}}": date_en_header,
        "{{TOTAL_AMOUNT_RU}}": total_ru,
        "{{TOTAL_AMOUNT_EN}}": f"{total:,.2f} USD ({total_en})",
        "{{TOTAL_NUM_RU}}": f"{total:,.2f}".replace(",", " ").replace(".", ","),
        "{{TOTAL_NUM_EN}}": f"{total:,.2f}",
        "{{CITY_RU}}": city,
        "{{CITY_EN}}": city,
        "{{CLIENT_NAME_RU}}": client["name_ru"],
        "{{CLIENT_NAME_EN}}": client["name_en"],
        "{{CLIENT_ADDRESS_RU}}": client["address_ru"],
        "{{CLIENT_ADDRESS_EN}}": client["address_en"],
        "{{CLIENT_BIN_RU}}": client["bin_ru"],
        "{{CLIENT_BIN_EN}}": client["bin_en"],
        "{{CLIENT_BANK_RU_1}}": multiline_value(client["bank_ru"], 0),
        "{{CLIENT_BANK_RU_2}}": multiline_value(client["bank_ru"], 1),
        "{{CLIENT_BANK_RU_3}}": multiline_value(client["bank_ru"], 2),
        "{{CLIENT_BANK_EN_1}}": multiline_value(client["bank_en"], 0),
        "{{CLIENT_BANK_EN_2}}": multiline_value(client["bank_en"], 1),
        "{{CLIENT_BANK_EN_3}}": multiline_value(client["bank_en"], 2),
    }
    replace_docx_text(document, replacements)
    compact_contract_header(document.tables[0].cell(0, 2))
    appendix = document.tables[1]
    capacity = len(appendix.rows) - 4
    while len(items) > capacity:
        source = appendix.rows[-3]._tr
        appendix._tbl.insert(len(appendix.rows) - 1, copy.deepcopy(source))
        capacity += 1
    total_row = 2 + capacity
    for index in range(capacity):
        row = appendix.rows[2 + index]
        if index < len(items):
            item = items[index]
            values = [item.get("russian_name") or item.get("product_name") or "", item.get("article") or "", item.get("quantity") or "", f"DAP г. {city}, Республика Казахстан.", f"{float(item.get('unit_price_usd') or 0):,.2f} USD", f"{float(item.get('total_price_usd') or 0):,.2f} USD"]
        else:
            values = ["", "", "", "", "", ""]
        for cell, value in zip(row.cells, values):
            set_docx_cell_text(cell, value)
    for cell in appendix.rows[total_row].cells[:-1]:
        set_docx_cell_text(cell, "Total / Всего")
    set_docx_cell_text(appendix.rows[total_row].cells[-1], f"{total:,.2f} USD")
    document.save(output_path)


def generate_documents(order_id, conn):
    order = conn.execute("SELECT o.*, c.* FROM orders o LEFT JOIN clients c ON c.client_id=o.client_id WHERE o.order_id=?", (order_id,)).fetchone()
    if not order:
        raise ValueError("Заказ не найден")
    if not order["client_id"]:
        raise ValueError("Для заказа не назначен клиент")
    if not clean_cell(order["contract_number"]) or not clean_cell(order["contract_date"]):
        raise ValueError("Для генерации нужны номер и дата контракта")
    items = [dict(row) for row in conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY line_number", (order_id,))]
    client = {key: order[key] for key in ("name_ru", "name_en", "address_ru", "address_en", "bin_ru", "bin_en", "bank_ru", "bank_en")}
    order_folder = Path(order["folder_path"])
    order_folder.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime(DOCUMENT_TIMESTAMP_FORMAT)
    contract_number = safe_filename(order["contract_number"])
    client_file_name = safe_filename(re.sub(r"^(ТОО|АО|ИП)\s+", "", client["name_ru"]).replace("«", "").replace("»", ""))
    files = [
        ("contract_original", f"{contract_number} Контракт между Golmax и {client_file_name}_{timestamp}.docx", generate_contract),
        ("invoice", f"Инвойс GOLMAX{contract_number}_{timestamp}.xlsx", generate_invoice),
        ("packing", f"Упаковочный лист GOLMAX{contract_number}_{timestamp}.xlsx", generate_packing_list),
    ]
    created = []
    warnings = ["Вес брутто в шаблоне не рассчитывается автоматически и помечен как не указанный."]
    for document_type, filename, generator in files:
        path = order_folder / filename
        generator(order, items, client, path)
        conn.execute("INSERT INTO documents (order_id, document_type, file_name, file_path) VALUES (?, ?, ?, ?)", (order_id, document_type, filename, str(path)))
        created.append(filename)
    conn.commit()
    return created, warnings


class Handler(BaseHTTPRequestHandler):
    server_version = "ABNSolution/1.0"

    def _content_length(self, limit):
        raw_length = self.headers.get("Content-Length")
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self.send_json({"error": "Transfer-Encoding не поддерживается"}, 400)
            return None
        if raw_length is None:
            self.close_connection = True
            self.send_json({"error": "Требуется Content-Length"}, 411)
            return None
        if not raw_length.isascii() or not raw_length.isdecimal():
            self.close_connection = True
            self.send_json({"error": "Некорректный Content-Length"}, 400)
            return None
        if len(raw_length) > 12:
            self.close_connection = True
            self.send_json({"error": "Размер тела запроса превышает лимит"}, 413)
            return None
        length = int(raw_length)
        if length > limit:
            self.close_connection = True
            self.send_json({"error": "Размер тела запроса превышает лимит"}, 413)
            return None
        return length

    def _read_request_body(self, limit):
        length = self._content_length(limit)
        if length is None:
            return None
        chunks = []
        remaining = length
        while remaining:
            chunk = self.rfile.read(min(remaining, REQUEST_READ_CHUNK_BYTES))
            if not chunk:
                self.close_connection = True
                self.send_json({"error": "Тело запроса прочитано не полностью"}, 400)
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_multipart_form(self, limit):
        body = self._read_request_body(limit)
        if body is None:
            return None
        content_type = self.headers.get("Content-Type", "")
        try:
            header = b"MIME-Version: 1.0\r\n" + f"Content-Type: {content_type}\r\n\r\n".encode("ascii", errors="strict")
            message = BytesParser(policy=email.policy.default).parsebytes(header + body)
        except (UnicodeError, ValueError, AssertionError):
            self.send_json({"error": "Некорректное multipart-тело"}, 400)
            return None
        if message.get_content_type() != "multipart/form-data" or not message.is_multipart():
            self.send_json({"error": "Некорректное multipart-тело"}, 400)
            return None
        fields = {}
        for index, part in enumerate(message.iter_parts(), 1):
            if index > 32 or part.get_content_disposition() != "form-data":
                self.send_json({"error": "Недопустимое количество или формат частей multipart"}, 400)
                return None
            name = part.get_param("name", header="content-disposition")
            if not name:
                self.send_json({"error": "Multipart-часть не содержит имени поля"}, 400)
                return None
            value = part.get_payload(decode=True) or b""
            fields.setdefault(name, []).append(MultipartPart(part.get_filename(), value))
        return MultipartForm(fields)

    def _validated_upload_bytes(self, upload, allowed_extensions):
        content = upload.file.getvalue()
        validate_upload_content(upload.filename, content, allowed_extensions)
        return content

    def _check_mutation_source(self):
        port = self.server.server_port
        allowed_hosts = {"127.0.0.1", "localhost"}

        def allowed_url(value, require_origin=False):
            try:
                parsed = urllib.parse.urlsplit(value)
                if (
                    parsed.scheme.lower() != "http"
                    or parsed.hostname not in allowed_hosts
                    or parsed.port != port
                    or parsed.username is not None
                    or parsed.password is not None
                ):
                    return False
                if require_origin and (parsed.path or parsed.query or parsed.fragment):
                    return False
                return True
            except (AttributeError, ValueError):
                return False

        host = self.headers.get("Host", "")
        if not allowed_url(f"http://{host}", require_origin=True):
            self.send_json({"error": "Недопустимый Host"}, 403)
            return False

        origin = self.headers.get("Origin")
        source = origin if origin is not None else self.headers.get("Referer", "")
        if not source or not allowed_url(source, require_origin=origin is not None):
            self.send_json({"error": "Недопустимый источник запроса"}, 403)
            return False

        path = urlparse(self.path).path
        bodyless = (
            self.command == "DELETE"
            or self.command == "POST" and re.fullmatch(r"/api/orders/\d+/(?:generate-documents|translate)", path)
        )
        if bodyless:
            return True
        is_multipart = (
            path in {"/api/orders/import", "/api/base-update/import"}
            or re.fullmatch(r"/api/orders/\d+/(?:documents|identification-targets/import)", path)
            or re.fullmatch(r"/api/identification-acts/\d+/import", path)
        )
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        expected = "multipart/form-data" if is_multipart else "application/json"
        if content_type != expected:
            self.send_json({"error": f"Content-Type должен быть {expected}"}, 415)
            return False
        if is_multipart:
            limit = MAX_DOCUMENT_UPLOAD_BYTES if re.fullmatch(r"/api/orders/\d+/documents", path) else MAX_DATA_IMPORT_BYTES
        else:
            limit = MAX_JSON_BODY_BYTES
        if self._content_length(limit) is None:
            return False
        return True

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        request_target = urlparse(self.path)
        path = request_target.path
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if path == "/api/health":
            self.send_json({"ok": True})
            return
        if path == "/api/clients":
            with db_connection() as conn:
                clients = [dict(row) for row in conn.execute("SELECT * FROM clients ORDER BY name_ru")]
            self.send_json({"clients": clients})
            return
        if path == "/api/orders":
            with db_connection() as conn:
                orders = [dict(row) for row in conn.execute(
                    "SELECT o.*, s.name supplier_name FROM orders o JOIN suppliers s ON s.supplier_id=o.supplier_id ORDER BY o.added_at DESC"
                )]
            self.send_json({"orders": orders})
            return
        if path == "/api/parts":
            params = query_params(self.path)
            search = params.get("search", "").strip()
            with db_connection() as conn:
                if search:
                    like = f"%{search}%"
                    parts = [dict(row) for row in conn.execute("""SELECT p.*, s.name supplier_name,
                        (SELECT GROUP_CONCAT(a.name, ' · ') FROM identification_act_parts ap
                         JOIN identification_acts a ON a.act_id=ap.act_id WHERE ap.part_id=p.part_id) identification_act_names
                        FROM parts p JOIN suppliers s ON s.supplier_id=p.supplier_id
                        WHERE p.article LIKE ? OR p.original_name LIKE ? OR COALESCE(p.russian_name,'') LIKE ? ORDER BY p.article""", (like, like, like))]
                else:
                    parts = [dict(row) for row in conn.execute("""SELECT p.*, s.name supplier_name,
                        (SELECT GROUP_CONCAT(a.name, ' · ') FROM identification_act_parts ap
                         JOIN identification_acts a ON a.act_id=ap.act_id WHERE ap.part_id=p.part_id) identification_act_names
                        FROM parts p JOIN suppliers s ON s.supplier_id=p.supplier_id ORDER BY p.article""")]
            self.send_json({"parts": parts})
            return
        if path == "/api/identification-acts":
            with db_connection() as conn:
                acts = [dict(row) for row in conn.execute(
                    """SELECT a.act_id, a.name, a.created_at, COUNT(ap.part_id) part_count
                       FROM identification_acts a LEFT JOIN identification_act_parts ap ON ap.act_id=a.act_id
                       GROUP BY a.act_id ORDER BY a.created_at DESC, a.act_id DESC"""
                )]
            self.send_json({"acts": acts})
            return
        act_match = re.fullmatch(r"/api/identification-acts/(\d+)", path)
        if act_match:
            act_id = int(act_match.group(1))
            with db_connection() as conn:
                act = conn.execute("SELECT act_id, name, created_at FROM identification_acts WHERE act_id=?", (act_id,)).fetchone()
                if not act:
                    self.send_json({"error": "Акт идентификации не найден"}, 404)
                    return
                payload = dict(act)
                payload["parts"] = [dict(row) for row in conn.execute(
                    """SELECT p.part_id, p.article, p.original_name, p.russian_name, s.name supplier_name
                       FROM identification_act_parts ap JOIN parts p ON p.part_id=ap.part_id
                       JOIN suppliers s ON s.supplier_id=p.supplier_id
                       WHERE ap.act_id=? ORDER BY p.article""", (act_id,)
                )]
            self.send_json(payload)
            return
        order_match = re.fullmatch(r"/api/orders/(\d+)", path)
        if order_match:
            order_id = int(order_match.group(1))
            with db_connection() as conn:
                order = conn.execute("SELECT o.*, s.name supplier_name, c.name_ru client_name_ru, c.name_en client_name_en FROM orders o JOIN suppliers s ON s.supplier_id=o.supplier_id LEFT JOIN clients c ON c.client_id=o.client_id WHERE o.order_id=?", (order_id,)).fetchone()
                if not order:
                    self.send_json({"error": "Заказ не найден"}, 404)
                    return
                payload = dict(order)
                payload["client"] = dict(conn.execute("SELECT * FROM clients WHERE client_id=?", (payload["client_id"],)).fetchone()) if payload.get("client_id") else None
                payload["items"] = [dict(row) for row in conn.execute("""SELECT oi.*, COALESCE(p.requires_identification_act, 0) requires_identification_act,
                    (SELECT GROUP_CONCAT(a.name, ' · ') FROM identification_act_parts ap
                     JOIN identification_acts a ON a.act_id=ap.act_id WHERE ap.part_id=oi.part_id) identification_act_names
                    FROM order_items oi LEFT JOIN parts p ON p.part_id=oi.part_id
                    WHERE oi.order_id=? ORDER BY oi.line_number""", (order_id,))]
                payload["documents"] = [dict(row) for row in conn.execute("SELECT * FROM documents WHERE order_id=? ORDER BY added_at", (order_id,))]
                payload["tasks"] = [dict(row) for row in conn.execute("SELECT * FROM order_tasks WHERE order_id=? ORDER BY task_id", (order_id,))]
            self.send_json(payload)
            return
        if path == "/":
            path = "/index.html"
        if (
            request_target.scheme or request_target.netloc
            or "%" in path or "\x00" in path or "\\" in path or ":" in path
            or not path.startswith("/") or path.startswith("//")
            or any(part == ".." for part in path.split("/"))
        ):
            self.send_error(404)
            return
        requested_name = path[1:]
        public_names = {name.casefold(): name for name in PUBLIC_STATIC_FILES}
        canonical_name = public_names.get(requested_name.casefold())
        if canonical_name:
            root = ROOT.resolve()
            file_path = root / canonical_name
            try:
                resolved_path = file_path.resolve(strict=True)
            except OSError:
                resolved_path = None
            if (
                not file_path.is_symlink()
                and resolved_path is not None
                and resolved_path.parent == root
                and resolved_path.is_file()
            ):
                body = resolved_path.read_bytes()
                content_type = mimetypes.guess_type(canonical_name)[0] or "application/octet-stream"
                if canonical_name.endswith((".html", ".css", ".js")):
                    content_type += "; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        self.send_error(404)

    def do_POST(self):
        if not self._check_mutation_source():
            return
        path = urlparse(self.path).path
        target_import_match = re.fullmatch(r"/api/orders/(\d+)/identification-targets/import", path)
        if target_import_match:
            order_id = int(target_import_match.group(1))
            form = self._read_multipart_form(MAX_DATA_IMPORT_BYTES)
            if form is None:
                return
            upload = form["file"] if "file" in form else None
            if upload is None or not getattr(upload, "filename", None):
                self.send_json({"error": "Выберите Excel-файл .xlsx"}, 400)
                return
            try:
                original_name = Path(upload.filename).name
                workbook_bytes = self._validated_upload_bytes(upload, {".xlsx"})
                workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=True)
                sheet = workbook.active
                articles = []
                seen_articles = set()
                for row_number, row in enumerate(sheet.iter_rows(min_col=1, max_col=1), 1):
                    cell = row[0]
                    value = cell.value
                    if row_number == 1 and header_key(value) in {"артикул", "article", "partnumber", "номерзапчасти"}:
                        continue
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer():
                        number = int(value)
                        number_format = str(cell.number_format or "")
                        value = f"{number:0{len(number_format)}d}" if re.fullmatch(r"0+", number_format) else str(number)
                    article = clean_cell(value)
                    key = article_key(article)
                    if key and key not in seen_articles:
                        articles.append((key, article))
                        seen_articles.add(key)
                workbook.close()
                if not articles:
                    self.send_json({"error": "В колонке A не найдены артикулы"}, 400)
                    return
                with db_connection() as conn:
                    if not conn.execute("SELECT 1 FROM orders WHERE order_id=?", (order_id,)).fetchone():
                        self.send_json({"error": "Заказ не найден"}, 404)
                        return
                    order_items = [dict(row) for row in conn.execute("""SELECT oi.order_item_id, oi.article, COALESCE(oi.part_id, p.part_id) part_id
                        FROM order_items oi LEFT JOIN parts p ON upper(trim(p.article))=upper(trim(oi.article))
                        WHERE oi.order_id=?""", (order_id,))]
                    order_articles = {}
                    for item in order_items:
                        key = article_key(item["article"])
                        if key:
                            order_articles.setdefault(key, []).append(item["order_item_id"])
                    matched_keys = [key for key, _ in articles if key in order_articles]
                    matched_ids = sorted({item_id for key in matched_keys for item_id in order_articles[key]})
                    unmatched = [article for key, article in articles if key not in order_articles]
                    matched_part_ids = sorted({item["part_id"] for item in order_items if item["order_item_id"] in matched_ids and item["part_id"]})
                    conn.executemany("UPDATE parts SET requires_identification_act=1 WHERE part_id=?", [(part_id,) for part_id in matched_part_ids])
                    conn.commit()
                self.send_json({"ok": True, "matched_articles": len(matched_keys), "matched_positions": len(matched_ids), "matched_order_item_ids": matched_ids, "flagged_part_ids": matched_part_ids, "unmatched_count": len(unmatched), "unmatched_articles": unmatched[:50]})
            except (ValidationError, ValueError) as error:
                self.send_json({"error": str(error)}, 400)
            except Exception:
                self.send_json({"error": "Не удалось прочитать файл. Убедитесь, что это корректный Excel .xlsx с артикулами в колонке A."}, 400)
            return
        if path == "/api/identification-acts":
            try:
                name = str(read_json_body(self).get("name", "")).strip().replace("\\", "/").rsplit("/", 1)[-1]
                if not name:
                    self.send_json({"error": "Укажите название акта"}, 400)
                    return
                if len(name) > 240:
                    self.send_json({"error": "Название акта не должно превышать 240 символов"}, 400)
                    return
                with db_connection() as conn:
                    cursor = conn.execute("INSERT INTO identification_acts (name) VALUES (?)", (name,))
                    conn.commit()
                    act_id = cursor.lastrowid
                self.send_json({"ok": True, "act_id": act_id})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        act_parts_match = re.fullmatch(r"/api/identification-acts/(\d+)/parts", path)
        if act_parts_match:
            act_id = int(act_parts_match.group(1))
            try:
                part_id = int(read_json_body(self).get("part_id", 0))
                with db_connection() as conn:
                    if not conn.execute("SELECT 1 FROM identification_acts WHERE act_id=?", (act_id,)).fetchone():
                        self.send_json({"error": "Акт идентификации не найден"}, 404)
                        return
                    if not conn.execute("SELECT 1 FROM parts WHERE part_id=?", (part_id,)).fetchone():
                        self.send_json({"error": "Запчасть не найдена"}, 404)
                        return
                    cursor = conn.execute("INSERT OR IGNORE INTO identification_act_parts (act_id, part_id) VALUES (?, ?)", (act_id, part_id))
                    conn.commit()
                self.send_json({"ok": True, "added": cursor.rowcount == 1})
            except (ValueError, json.JSONDecodeError) as error:
                self.send_json({"error": str(error)}, 400)
            return
        act_import_match = re.fullmatch(r"/api/identification-acts/(\d+)/import", path)
        if act_import_match:
            act_id = int(act_import_match.group(1))
            form = self._read_multipart_form(MAX_DATA_IMPORT_BYTES)
            if form is None:
                return
            upload = form["file"] if "file" in form else None
            if upload is None or not getattr(upload, "filename", None):
                self.send_json({"error": "Выберите XLSX-файл"}, 400)
                return
            temp = IDENTIFICATION_ACTS_DIR / f".import-{uuid.uuid4().hex}.xlsx"
            try:
                upload_bytes = self._validated_upload_bytes(upload, {".xlsx"})
                with db_connection() as conn:
                    if not conn.execute("SELECT 1 FROM identification_acts WHERE act_id=?", (act_id,)).fetchone():
                        self.send_json({"error": "Акт идентификации не найден"}, 404)
                        return
                    temp.write_bytes(upload_bytes)
                    workbook = load_workbook(temp, read_only=True, data_only=True)
                    sheet = workbook.active
                    rows = list(sheet.iter_rows(values_only=True))
                    workbook.close()
                    supplier = conn.execute("SELECT supplier_id FROM suppliers WHERE name=?", (SUPPLIER_NAME,)).fetchone()
                    attached = created = skipped = 0
                    seen = set()
                    for row_number, row in enumerate(rows, 1):
                        article = clean_cell(row[0] if row else "")
                        russian_name = clean_cell(row[1] if len(row) > 1 else "")
                        if not article and not russian_name:
                            continue
                        if row_number == 1 and (article.lower().startswith("артикул") or article.lower() in {"article", "part number", "номер запчасти"}):
                            continue
                        if not article:
                            skipped += 1
                            continue
                        key = article.strip().upper()
                        if key in seen:
                            skipped += 1
                            continue
                        seen.add(key)
                        part = conn.execute("SELECT part_id FROM parts WHERE upper(trim(article))=upper(trim(?))", (article,)).fetchone()
                        if not part:
                            if not russian_name:
                                skipped += 1
                                continue
                            cursor = conn.execute(
                                "INSERT INTO parts (supplier_id, article, original_name, russian_name, is_unconfirmed) VALUES (?, ?, ?, ?, 1)",
                                (supplier["supplier_id"], article, russian_name, russian_name),
                            )
                            part_id = cursor.lastrowid
                            created += 1
                        else:
                            part_id = part["part_id"]
                        cursor = conn.execute("INSERT OR IGNORE INTO identification_act_parts (act_id, part_id) VALUES (?, ?)", (act_id, part_id))
                        attached += cursor.rowcount == 1
                        skipped += cursor.rowcount == 0
                    conn.commit()
                self.send_json({"ok": True, "attached": attached, "created": created, "skipped": skipped})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            finally:
                temp.unlink(missing_ok=True)
            return
        generate_match = re.fullmatch(r"/api/orders/(\d+)/generate-documents", path)
        if generate_match:
            try:
                with db_connection() as conn:
                    files, warnings = generate_documents(int(generate_match.group(1)), conn)
                self.send_json({"ok": True, "files": files, "warnings": warnings})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        translate_match = re.fullmatch(r"/api/orders/(\d+)/translate", path)
        if translate_match:
            order_id = int(translate_match.group(1))
            try:
                with db_connection() as conn:
                    if not conn.execute("SELECT 1 FROM orders WHERE order_id=?", (order_id,)).fetchone():
                        self.send_json({"error": "Заказ не найден"}, 404)
                        return
                    result = translate_order_items(conn, order_id)
                    conn.commit()
                if result["timed_out"]:
                    result["message"] = f"Перевод прерван по лимиту времени; не переведено позиций: {result['failed']}. Запустите перевод ещё раз."
                self.send_json({"ok": True, **result})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        document_match = re.fullmatch(r"/api/orders/(\d+)/documents", path)
        if document_match:
            order_id = int(document_match.group(1))
            form = self._read_multipart_form(MAX_DOCUMENT_UPLOAD_BYTES)
            if form is None:
                return
            upload = form["file"] if "file" in form else None
            document_type = str(form.getfirst("document_type") or "other").strip()
            allowed_types = {"contract_signed", "gtd", "permit", "other"}
            if document_type not in allowed_types:
                self.send_json({"error": "Недопустимый тип документа"}, 400)
                return
            if upload is None or not getattr(upload, "filename", None):
                self.send_json({"error": "Выберите файл"}, 400)
                return
            original_name = Path(upload.filename).name
            filename = safe_filename(original_name)
            if not filename or Path(filename).suffix.lower() not in {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".jpg", ".jpeg", ".png"}:
                self.send_json({"error": "Поддерживаются PDF, DOCX, XLSX и изображения"}, 400)
                return
            try:
                upload_bytes = self._validated_upload_bytes(upload, {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".jpg", ".jpeg", ".png"})
            except ValidationError as error:
                self.send_json({"error": str(error)}, 400)
                return
            try:
                with db_connection() as conn:
                    order = conn.execute("SELECT folder_path FROM orders WHERE order_id=?", (order_id,)).fetchone()
                    if not order:
                        self.send_json({"error": "Заказ не найден"}, 404)
                        return
                    folder = Path(order["folder_path"]).resolve()
                    supplier_root = SUPPLIER_DIR.resolve()
                    if folder.parent != supplier_root or not folder.is_dir():
                        self.send_json({"error": "Папка заказа недоступна"}, 400)
                        return
                    destination = folder / filename
                    if destination.exists():
                        destination = folder / f"{destination.stem}_{uuid.uuid4().hex[:8]}{destination.suffix}"
                    destination.write_bytes(upload_bytes)
                    conn.execute("INSERT INTO documents (order_id, document_type, file_name, file_path) VALUES (?, ?, ?, ?)", (order_id, document_type, destination.name, str(destination)))
                    conn.commit()
                self.send_json({"ok": True, "file_name": destination.name})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        if path == "/api/base-update/template":
            try:
                payload = read_json_body(self)
                mode = payload.get("mode", "new")
                if mode == "missing":
                    with db_connection() as conn:
                        source_rows = [dict(row) for row in conn.execute("SELECT article, original_name, russian_name, unit_weight_kg, tnved_code, oktru_code FROM parts ORDER BY article")]
                    # ОКТРУ сам по себе не считается основанием для дополнения.
                    rows = [row for row in source_rows if any(not clean_cell(row.get(field)) for field in ("russian_name", "unit_weight_kg", "tnved_code"))]
                    prefix = "Дополнение_базы"
                else:
                    rows = []
                    prefix = "Пополнение_базы"
                path = create_base_update_workbook(rows, prefix)
                self.send_json({"ok": True, "file": str(path), "rows": len(rows)})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        if path == "/api/base-update/import":
            form = self._read_multipart_form(MAX_DATA_IMPORT_BYTES)
            if form is None:
                return
            upload = form["file"] if "file" in form else None
            if upload is None or not getattr(upload, "filename", None):
                self.send_json({"error": "Выберите XLSX-файл"}, 400)
                return
            try:
                upload_bytes = self._validated_upload_bytes(upload, {".xlsx"})
            except ValidationError as error:
                self.send_json({"error": str(error)}, 400)
                return
            temp = BASE_UPDATE_DIR / f".import-{uuid.uuid4().hex}.xlsx"
            try:
                BASE_UPDATE_DIR.mkdir(exist_ok=True)
                temp.write_bytes(upload_bytes)
                rows = import_base_update(temp)
                with db_connection() as conn:
                    supplier = conn.execute("SELECT supplier_id FROM suppliers WHERE name=?", (SUPPLIER_NAME,)).fetchone()
                    for row in rows:
                        existing = conn.execute("SELECT part_id FROM parts WHERE upper(trim(article)) = upper(trim(?))", (row["article"],)).fetchone()
                        values = (
                            row["article"], row.get("original_name", "") or row["article"], row.get("russian_name") or None,
                            row.get("unit_weight_kg") if row.get("unit_weight_kg") != "" else None,
                            row.get("tnved_code") or None, row.get("oktru_code") or None,
                        )
                        if existing:
                            conn.execute("""UPDATE parts SET original_name=COALESCE(NULLIF(?, ''), original_name), russian_name=COALESCE(?, russian_name), unit_weight_kg=COALESCE(?, unit_weight_kg), tnved_code=COALESCE(?, tnved_code), oktru_code=COALESCE(?, oktru_code) WHERE part_id=?""", (*values[1:], existing["part_id"]))
                        else:
                            conn.execute("INSERT INTO parts (supplier_id, article, original_name, russian_name, unit_weight_kg, tnved_code, oktru_code, is_unconfirmed) VALUES (?,?,?,?,?,?,?,1)", (supplier["supplier_id"], *values))
                    conn.commit()
                saved = BASE_UPDATE_DIR / Path(upload.filename).name
                shutil.copy2(temp, saved)
                self.send_json({"ok": True, "rows": len(rows), "file": str(saved)})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            finally:
                temp.unlink(missing_ok=True)
            return
        if path != "/api/orders/import":
            self.send_error(404)
            return
        form = self._read_multipart_form(MAX_DATA_IMPORT_BYTES)
        if form is None:
            return
        upload = form["file"] if "file" in form else None
        if upload is None or not getattr(upload, "filename", None):
            self.send_json({"error": "Выберите PDF-файл"}, 400)
            return
        try:
            upload_bytes = self._validated_upload_bytes(upload, {".pdf"})
        except ValidationError as error:
            self.send_json({"error": str(error)}, 400)
            return
        order_name = str(form.getfirst("order_name") or Path(upload.filename).stem).strip() or "Новый заказ"
        safe_name = re.sub(r"[<>:\"/\\|?*]", "_", order_name).strip(" .") or "Новый заказ"
        order_number = str(form.getfirst("order_number") or f"GP-{datetime.now():%Y%m%d-%H%M%S}").strip()
        client_id = int(str(form.getfirst("client_id") or "0").strip() or 0)
        contract_number = str(form.getfirst("contract_number") or "").strip()
        contract_date = str(form.getfirst("contract_date") or "").strip()
        delivery_city = str(form.getfirst("delivery_city") or "Уральск").strip() or "Уральск"
        packing = str(form.getfirst("packing") or "Коробка").strip() or "Коробка"
        if not client_id or not contract_number or not contract_date:
            self.send_json({"error": "Укажите клиента, номер контракта и дату контракта"}, 400)
            return
        temp = ROOT / "data" / f".upload-{uuid.uuid4().hex}.pdf"
        temp.write_bytes(upload_bytes)
        try:
            with db_connection() as conn:
                rows = enrich_rows(parse_pdf(temp), conn)
                supplier = conn.execute("SELECT supplier_id FROM suppliers WHERE name=?", (SUPPLIER_NAME,)).fetchone()
                if not conn.execute("SELECT 1 FROM clients WHERE client_id=?", (client_id,)).fetchone():
                    self.send_json({"error": "Выбранный клиент не найден"}, 400)
                    return
                for item in rows:
                    if item.get("part_id"):
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO parts (supplier_id, article, original_name, russian_name, unit_weight_kg, tnved_code, oktru_code, is_unconfirmed) VALUES (?,?,?,?,?,?,?,1)",
                        (supplier["supplier_id"], item["article"], item["description"] or item["article"], item.get("russian_name") or None, item.get("unit_weight_kg") if item.get("unit_weight_kg") not in (None, "") else None, item.get("tnved_code") or None, item.get("oktru_code") or None),
                    )
                    part = conn.execute("SELECT part_id FROM parts WHERE upper(trim(article)) = upper(trim(?))", (item["article"],)).fetchone()
                    item["part_id"] = part["part_id"] if part else None
                    item["matched"] = True
                order_folder = SUPPLIER_DIR / safe_name
                order_folder.mkdir(parents=True, exist_ok=False)
                original_path = order_folder / Path(upload.filename).name
                shutil.copy2(temp, original_path)
                total = round(sum(item["total_price_usd"] for item in rows), 2)
                cursor = conn.execute(
                    "INSERT INTO orders (supplier_id, order_number, name, order_date, total_price_usd, folder_path, client_id, contract_number, contract_date, delivery_city, packing) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (supplier["supplier_id"], order_number, safe_name, datetime.now().date().isoformat(), total, str(order_folder), client_id, contract_number, contract_date, delivery_city, packing),
                )
                order_id = cursor.lastrowid
                for index, item in enumerate(rows, 1):
                    conn.execute(
                        "INSERT INTO order_items (order_id,line_number,part_id,product_name,article,quantity,unit_price_usd,total_price_usd,unit_weight_kg,total_weight_kg,tnved_code,oktru_code,russian_name) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (order_id, index, item["part_id"], item["description"], item["article"], item["quantity"], item["unit_price_usd"], item["total_price_usd"], item["unit_weight_kg"] if item["unit_weight_kg"] not in (None, "") else None, item["total_weight_kg"], item["tnved_code"] or None, item["oktru_code"] or None, item["russian_name"] or None),
                    )
                conn.execute("INSERT INTO documents (order_id, document_type, file_name, file_path) VALUES (?, 'other', ?, ?)", (order_id, Path(upload.filename).name, str(original_path)))
                conn.commit()
            self.send_json({"order_id": order_id, "order_number": order_number, "name": safe_name, "folder_path": str(order_folder), "rows": rows, "total_price_usd": total})
        except sqlite3.IntegrityError as error:
            self.send_json({"error": f"Не удалось создать заказ: {error}"}, 409)
        except Exception as error:
            self.send_json({"error": str(error)}, 400)
        finally:
            temp.unlink(missing_ok=True)

    def do_PUT(self):
        if not self._check_mutation_source():
            return
        target_match = re.fullmatch(r"/api/orders/(\d+)/identification-targets", request_path(self.path))
        if target_match:
            order_id = int(target_match.group(1))
            try:
                payload = read_json_body(self)
                raw_ids = payload.get("order_item_ids", [])
                if not isinstance(raw_ids, list):
                    raise ValidationError("Список позиций указан некорректно")
                try:
                    item_ids = sorted({int(value) for value in raw_ids})
                except (TypeError, ValueError):
                    raise ValidationError("Список позиций указан некорректно") from None
                if any(item_id <= 0 for item_id in item_ids):
                    raise ValidationError("Список позиций указан некорректно")
                with db_connection() as conn:
                    if not conn.execute("SELECT 1 FROM orders WHERE order_id=?", (order_id,)).fetchone():
                        self.send_json({"error": "Заказ не найден"}, 404)
                        return
                    existing_ids = {row[0] for row in conn.execute("SELECT order_item_id FROM order_items WHERE order_id=?", (order_id,))}
                    if not set(item_ids).issubset(existing_ids):
                        raise ValidationError("В списке есть позиции из другого заказа")
                    selected_part_ids = sorted({row[0] for row in conn.execute(
                        f"SELECT DISTINCT part_id FROM order_items WHERE order_id=? AND order_item_id IN ({','.join('?' for _ in item_ids)}) AND part_id IS NOT NULL",
                        (order_id, *item_ids),
                    )}) if item_ids else []
                    conn.executemany("UPDATE parts SET requires_identification_act=1 WHERE part_id=?", [(part_id,) for part_id in selected_part_ids])
                    conn.commit()
                self.send_json({"ok": True, "selected": len(item_ids), "flagged_part_ids": selected_part_ids})
            except (ValidationError, ValueError, json.JSONDecodeError) as error:
                self.send_json({"error": str(error)}, 400)
            return
        requirement_match = re.fullmatch(r"/api/parts/(\d+)/identification-requirement", request_path(self.path))
        if requirement_match:
            try:
                payload = read_json_body(self)
                value = payload.get("requires_identification_act")
                if value not in (True, False, 0, 1):
                    raise ValidationError("Укажите значение признака")
                required = int(bool(value))
                part_id = int(requirement_match.group(1))
                with db_connection() as conn:
                    exists = conn.execute("SELECT 1 FROM parts WHERE part_id=?", (part_id,)).fetchone()
                    if not exists:
                        self.send_json({"error": "Запчасть не найдена"}, 404)
                        return
                    conn.execute("UPDATE parts SET requires_identification_act=? WHERE part_id=?", (required, part_id))
                    conn.commit()
                self.send_json({"ok": True, "requires_identification_act": required})
            except (ValidationError, ValueError, json.JSONDecodeError) as error:
                self.send_json({"error": str(error)}, 400)
            return
        part_match = re.fullmatch(r"/api/parts/(\d+)", request_path(self.path))
        if part_match:
            try:
                payload = read_json_body(self)
                with db_connection() as conn:
                    update_part(conn, int(part_match.group(1)), payload)
                    conn.commit()
                self.send_json({"ok": True})
            except (ValidationError, LookupError, ValueError, json.JSONDecodeError) as error:
                self.send_json({"error": str(error)}, 400)
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        order_match = re.fullmatch(r"/api/orders/(\d+)", request_path(self.path))
        if not order_match:
            self.send_error(404)
            return
        try:
            payload = read_json_body(self)
            order_id = int(order_match.group(1))
            with db_connection() as conn:
                update_order(conn, order_id, payload)
                conn.commit()
            self.send_json({"ok": True})
        except LookupError as error:
            self.send_json({"error": str(error)}, 404)
        except (ValidationError, ValueError, json.JSONDecodeError) as error:
            self.send_json({"error": str(error)}, 400)
        except Exception as error:
            self.send_json({"error": str(error)}, 400)

    def do_DELETE(self):
        if not self._check_mutation_source():
            return
        order_item_match = re.fullmatch(r"/api/orders/(\d+)/items/(\d+)", urlparse(self.path).path)
        if order_item_match:
            order_id, order_item_id = map(int, order_item_match.groups())
            try:
                with db_connection() as conn:
                    item = conn.execute(
                        "SELECT order_item_id FROM order_items WHERE order_item_id=? AND order_id=?",
                        (order_item_id, order_id),
                    ).fetchone()
                    if not item:
                        self.send_json({"error": "Позиция не найдена в этом заказе"}, 404)
                        return
                    conn.execute(
                        "DELETE FROM order_items WHERE order_item_id=? AND order_id=?",
                        (order_item_id, order_id),
                    )
                    conn.execute(
                        "UPDATE orders SET total_price_usd=(SELECT COALESCE(SUM(total_price_usd), 0) FROM order_items WHERE order_id=?) WHERE order_id=?",
                        (order_id, order_id),
                    )
                    conn.commit()
                self.send_json({"ok": True})
            except Exception as error:
                self.send_json({"error": str(error)}, 400)
            return
        act_part_match = re.fullmatch(r"/api/identification-acts/(\d+)/parts/(\d+)", urlparse(self.path).path)
        if act_part_match:
            with db_connection() as conn:
                conn.execute("DELETE FROM identification_act_parts WHERE act_id=? AND part_id=?", (int(act_part_match.group(1)), int(act_part_match.group(2))))
                conn.commit()
            self.send_json({"ok": True})
            return
        act_match = re.fullmatch(r"/api/identification-acts/(\d+)", urlparse(self.path).path)
        if act_match:
            act_id = int(act_match.group(1))
            with db_connection() as conn:
                act = conn.execute("SELECT act_id FROM identification_acts WHERE act_id=?", (act_id,)).fetchone()
                if not act:
                    self.send_json({"error": "Акт идентификации не найден"}, 404)
                    return
                conn.execute("DELETE FROM identification_acts WHERE act_id=?", (act_id,))
                conn.commit()
            self.send_json({"ok": True})
            return
        order_match = re.fullmatch(r"/api/orders/(\d+)", urlparse(self.path).path)
        if not order_match:
            self.send_error(404)
            return
        order_id = int(order_match.group(1))
        try:
            with db_connection() as conn:
                order = conn.execute("SELECT order_id, folder_path FROM orders WHERE order_id=?", (order_id,)).fetchone()
                if not order:
                    self.send_json({"error": "Заказ не найден"}, 404)
                    return
                folder = Path(order["folder_path"]).resolve() if order["folder_path"] else None
                supplier_root = SUPPLIER_DIR.resolve()
                if folder and folder.exists() and folder.parent != supplier_root:
                    self.send_json({"error": "Папка заказа находится вне папки поставщика"}, 400)
                    return
                conn.execute("DELETE FROM orders WHERE order_id=?", (order_id,))
                conn.commit()
            if folder and folder.exists():
                shutil.rmtree(folder)
            self.send_json({"ok": True, "folder_deleted": bool(folder)})
        except Exception as error:
            self.send_json({"error": str(error)}, 400)

    def do_PATCH(self):
        if not self._check_mutation_source():
            return
        self.send_error(405, "PATCH is not supported")


if __name__ == "__main__":
    ensure_schema()
    port = int(os.environ.get("ABN_PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"ABN Solution: http://127.0.0.1:{port}")
    server.serve_forever()
