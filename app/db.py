import os
import aiosqlite
from app.settings import SQLITE_PATH

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS admin_users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS admin_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id INTEGER,
    action TEXT NOT NULL,
    entity TEXT,
    entity_id INTEGER,
    details TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(admin_id) REFERENCES admin_users(id)
);


CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT NOT NULL,
  phone TEXT,
  credit_balance REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  person_id INTEGER NOT NULL,
  category_id INTEGER NOT NULL,

  -- итоговая сумма счета (после 5% отката)
  amount REAL NOT NULL CHECK (amount >= 0),
  paid_amount REAL NOT NULL DEFAULT 0 CHECK (paid_amount >= 0),

  -- детализация для UI и отчетов
  unit_price REAL NOT NULL DEFAULT 0,
  quantity REAL NOT NULL DEFAULT 0,
  extra_services REAL NOT NULL DEFAULT 0,
  cashback5 INTEGER NOT NULL DEFAULT 0,

  description TEXT,
  issued_at TEXT NOT NULL DEFAULT (datetime('now')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY(person_id) REFERENCES people(id) ON DELETE CASCADE,
  FOREIGN KEY(category_id) REFERENCES categories(id)
);


CREATE INDEX IF NOT EXISTS idx_invoices_person_unpaid
ON invoices(person_id, issued_at)
WHERE (amount > paid_amount);

CREATE INDEX IF NOT EXISTS idx_invoices_category_unpaid
ON invoices(category_id, issued_at)
WHERE (amount > paid_amount);

CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  person_id INTEGER NOT NULL,
  admin_id INTEGER NOT NULL,
  amount REAL NOT NULL CHECK (amount >= 0),
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY(person_id) REFERENCES people(id) ON DELETE CASCADE,
  FOREIGN KEY(admin_id) REFERENCES admin_users(id)
);

CREATE TABLE IF NOT EXISTS invoice_allocations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  payment_id INTEGER NOT NULL,
  invoice_id INTEGER NOT NULL,
  amount REAL NOT NULL CHECK (amount >= 0),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY(payment_id) REFERENCES payments(id) ON DELETE CASCADE,
  FOREIGN KEY(invoice_id) REFERENCES invoices(id) ON DELETE CASCADE,
  UNIQUE(payment_id, invoice_id)
);
"""

class DB:
    conn: aiosqlite.Connection | None = None

    @classmethod
    async def init(cls):
        os.makedirs(os.path.dirname(SQLITE_PATH) or ".", exist_ok=True)
        cls.conn = await aiosqlite.connect(SQLITE_PATH)
        cls.conn.row_factory = aiosqlite.Row
        await cls.conn.executescript(SCHEMA_SQL)
        await ensure_invoice_columns(cls.conn)
        await cls.conn.commit()

    @classmethod
    async def close(cls):
        if cls.conn:
            await cls.conn.close()
            cls.conn = None

async def fetchone(conn, sql: str, params: tuple = ()):
    cur = await conn.execute(sql, params)
    row = await cur.fetchone()
    await cur.close()
    return row

async def fetchall(conn, sql: str, params: tuple = ()):
    cur = await conn.execute(sql, params)
    rows = await cur.fetchall()
    await cur.close()
    return rows

async def _column_exists(conn, table: str, col: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    rows = await cur.fetchall()
    await cur.close()
    return any(r[1] == col for r in rows)  # r[1] = name

async def ensure_invoice_columns(conn):
    # добавляем колонки, если это старая база
    if not await _column_exists(conn, "invoices", "unit_price"):
        await conn.execute("ALTER TABLE invoices ADD COLUMN unit_price REAL NOT NULL DEFAULT 0")
        await conn.execute("UPDATE invoices SET unit_price = amount WHERE unit_price = 0")

    if not await _column_exists(conn, "invoices", "quantity"):
        await conn.execute("ALTER TABLE invoices ADD COLUMN quantity REAL NOT NULL DEFAULT 0")
        await conn.execute("UPDATE invoices SET quantity = 1 WHERE quantity = 0")

    if not await _column_exists(conn, "invoices", "extra_services"):
        await conn.execute("ALTER TABLE invoices ADD COLUMN extra_services REAL NOT NULL DEFAULT 0")

    if not await _column_exists(conn, "invoices", "cashback5"):
        await conn.execute("ALTER TABLE invoices ADD COLUMN cashback5 INTEGER NOT NULL DEFAULT 0")
