PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS suppliers (
    supplier_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    folder_path TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    last_changed_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS clients (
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
);

CREATE TABLE IF NOT EXISTS parts (
    part_id INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(supplier_id),
    article TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    russian_name TEXT,
    tnved_code TEXT,
    oktru_code TEXT,
    unit_weight_kg NUMERIC CHECK (unit_weight_kg >= 0),
    is_unconfirmed INTEGER NOT NULL DEFAULT 0 CHECK (is_unconfirmed IN (0, 1)),
    requires_identification_act INTEGER NOT NULL DEFAULT 0 CHECK (requires_identification_act IN (0, 1)),
    source_file TEXT,
    source_row INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(article)) > 0),
    CHECK (length(trim(original_name)) > 0)
);

CREATE TABLE IF NOT EXISTS part_name_aliases (
    alias_id INTEGER PRIMARY KEY,
    part_id INTEGER NOT NULL REFERENCES parts(part_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'ru',
    UNIQUE(part_id, name, language)
);

CREATE TABLE IF NOT EXISTS part_price_history (
    price_history_id INTEGER PRIMARY KEY,
    part_id INTEGER NOT NULL REFERENCES parts(part_id) ON DELETE CASCADE,
    unit_price_usd NUMERIC NOT NULL CHECK (unit_price_usd >= 0),
    effective_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    source_order_id INTEGER,
    FOREIGN KEY (source_order_id) REFERENCES orders(order_id)
);

CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(supplier_id),
    order_number TEXT NOT NULL,
    name TEXT NOT NULL,
    order_date TEXT,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'needs_attention' CHECK (status IN ('needs_attention', 'in_progress', 'completed')),
    total_price_usd NUMERIC NOT NULL DEFAULT 0 CHECK (total_price_usd >= 0),
    folder_path TEXT,
    client_id INTEGER REFERENCES clients(client_id),
    contract_number TEXT,
    contract_date TEXT,
    delivery_city TEXT NOT NULL DEFAULT 'Уральск',
    packing TEXT NOT NULL DEFAULT 'Коробка',
    accountant_exported_at TEXT,
    lawyer_exported_at TEXT,
    UNIQUE(supplier_id, order_number)
);

CREATE TABLE IF NOT EXISTS order_items (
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
);

CREATE TABLE IF NOT EXISTS documents (
    document_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    document_type TEXT NOT NULL CHECK (document_type IN ('contract_original', 'contract_signed', 'invoice', 'packing', 'gtd', 'permit', 'other')),
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(order_id, file_path)
);

CREATE TABLE IF NOT EXISTS order_tasks (
    task_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    is_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS identification_acts (
    act_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    file_name TEXT,
    file_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS identification_act_parts (
    act_id INTEGER NOT NULL REFERENCES identification_acts(act_id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES parts(part_id),
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (act_id, part_id)
);

CREATE INDEX IF NOT EXISTS idx_parts_supplier ON parts(supplier_id);
CREATE INDEX IF NOT EXISTS idx_parts_tnved ON parts(tnved_code);
CREATE INDEX IF NOT EXISTS idx_orders_supplier ON orders(supplier_id);
CREATE INDEX IF NOT EXISTS idx_order_items_article ON order_items(article);
CREATE INDEX IF NOT EXISTS idx_documents_order ON documents(order_id);
CREATE INDEX IF NOT EXISTS idx_identification_act_parts_part ON identification_act_parts(part_id);

CREATE TRIGGER IF NOT EXISTS parts_updated_at
AFTER UPDATE OF article, original_name, russian_name, tnved_code, oktru_code, unit_weight_kg, is_unconfirmed ON parts
BEGIN
    UPDATE parts SET updated_at = CURRENT_TIMESTAMP WHERE part_id = NEW.part_id;
END;
