"""SQLite connection and schema. The schema is the contract between the parts."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS hosts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  tax_mode TEXT NOT NULL CHECK (tax_mode IN ('individual', 'business')),
  nipt TEXT,
  vat_registered INTEGER NOT NULL DEFAULT 0 CHECK (vat_registered IN (0, 1))
);
CREATE TABLE IF NOT EXISTS properties (
  id INTEGER PRIMARY KEY,
  host_id INTEGER NOT NULL REFERENCES hosts(id),
  name TEXT NOT NULL,
  certification TEXT NOT NULL DEFAULT 'none'
    CHECK (certification IN ('none', 'accommodation', 'agritourism')),
  guide TEXT NOT NULL DEFAULT '',         -- what any guest may know
  private_info TEXT NOT NULL DEFAULT ''   -- door code, wifi: only for a linked current stay
);
CREATE TABLE IF NOT EXISTS feeds (
  id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  source TEXT NOT NULL CHECK (source IN ('booking', 'airbnb')),
  url TEXT NOT NULL,                      -- secret: whoever has it can read the calendar
  last_sync_at TEXT,
  last_error TEXT,
  UNIQUE (property_id, source)
);
CREATE TABLE IF NOT EXISTS bookings (
  id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  source TEXT NOT NULL CHECK (source IN ('booking', 'airbnb', 'manual')),
  uid TEXT NOT NULL,
  check_in TEXT NOT NULL,
  check_out TEXT NOT NULL,                -- not a night
  kind TEXT NOT NULL CHECK (kind IN ('stay', 'block', 'unconfirmed')),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'missing', 'cancelled')),
  guest_name TEXT,
  phone_last4 TEXT,
  reservation_url TEXT,
  currency TEXT NOT NULL DEFAULT 'EUR' CHECK (currency IN ('ALL', 'EUR')),
  room_total_cents INTEGER CHECK (room_total_cents IS NULL OR room_total_cents >= 0),
  commission_cents INTEGER NOT NULL DEFAULT 0 CHECK (commission_cents >= 0),
  rate_to_all TEXT,                       -- ALL per 1 EUR
  paid_on TEXT,
  notes TEXT NOT NULL DEFAULT '',
  CHECK (check_out > check_in),
  UNIQUE (property_id, source, uid)
);
CREATE TABLE IF NOT EXISTS extras (
  id INTEGER PRIMARY KEY,
  booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('restaurant', 'drinks', 'sunbed', 'minibar', 'parking',
    'transfer', 'laundry', 'late_checkout', 'spa', 'other')),
  description TEXT NOT NULL,
  quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
  unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),  -- in the booking's currency
  service_date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY,
  booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id),
  status TEXT NOT NULL CHECK (status IN
    ('draft', 'approved', 'sending', 'sent', 'failed', 'unknown')),
  doc_id TEXT NOT NULL UNIQUE,            -- UUID, the same on every attempt
  payment_type TEXT NOT NULL CHECK (payment_type IN ('CASH', 'CARD', 'ACCOUNT', 'OTHER')),
  total_cents INTEGER NOT NULL,           -- hundredths of a lek
  created_at TEXT NOT NULL,
  approved_at TEXT,
  sent_at TEXT,
  provider TEXT,
  fiscal_ref TEXT,                        -- given by the provider, never made here
  error TEXT
);
CREATE TABLE IF NOT EXISTS invoice_lines (
  id INTEGER PRIMARY KEY,
  invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  category TEXT NOT NULL,                 -- 'room' or the kind of the extra
  description TEXT NOT NULL,
  quantity INTEGER NOT NULL,
  vat_percent INTEGER NOT NULL,
  gross_cents INTEGER NOT NULL,
  net_cents INTEGER NOT NULL,
  vat_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  guest_phone TEXT NOT NULL,
  booking_id INTEGER REFERENCES bookings(id),   -- linked by the host, never guessed
  mode TEXT NOT NULL DEFAULT 'draft' CHECK (mode IN ('draft', 'auto')),
  needs_host INTEGER NOT NULL DEFAULT 0 CHECK (needs_host IN (0, 1)),
  handled_until INTEGER NOT NULL DEFAULT 0,     -- last message the host saw when marking it handled
  UNIQUE (property_id, guest_phone)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  conversation_id INTEGER NOT NULL REFERENCES conversations(id),
  direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
  text TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('received', 'draft', 'sent', 'discarded')),
  author TEXT NOT NULL CHECK (author IN ('guest', 'claude', 'offline', 'host')),
  language TEXT,
  reason TEXT,                            -- why the host is needed
  external_id TEXT UNIQUE,                -- WhatsApp message id
  created_at TEXT NOT NULL
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database and make sure the schema is there."""
    target = Path(path) if path else config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request. Commit in the handler with `with db:`."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
