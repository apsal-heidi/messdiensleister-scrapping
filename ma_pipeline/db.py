"""SQLite master copy (PLAN 3.1). WAL, busy_timeout, one writer (core.write_lock for threads).

connect() creates every table idempotently. The workbook is an export of this database.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS candidates (
  id TEXT PRIMARY KEY,               -- ident(name_norm, domain) or ident(source, source_url)
  name TEXT NOT NULL,
  domain TEXT, website_url TEXT,
  source TEXT, source_url TEXT,      -- first source (all sources: candidate_sources)
  state TEXT, city TEXT, postcode TEXT,
  raw_json TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS candidate_sources (   -- many sources per candidate (recall check, overlap)
  candidate_id TEXT NOT NULL,
  source TEXT NOT NULL,              -- deumess | co2online | partner_sheet | lead_scraper | overture | web_search | partner_ref | ...
  source_url TEXT NOT NULL DEFAULT '',
  seen_at TEXT,
  PRIMARY KEY (candidate_id, source, source_url)
);
CREATE TABLE IF NOT EXISTS entities (            -- one row per legal entity
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target_id TEXT NOT NULL UNIQUE,    -- stable MD-001 ..., never reused
  name TEXT NOT NULL,                -- canonical legal name
  domain TEXT, website_url TEXT,
  register_court TEXT, register_number TEXT,
  provider_category TEXT,            -- allowed values of Data Dictionary provider_category
  eligibility TEXT,                  -- eligible | excluded | review | NULL (not decided)
  eligibility_reason TEXT,
  eligibility_url TEXT,              -- service page proving eligibility (primary_source_url)
  research_status TEXT DEFAULT 'Not started',   -- Not started | Researched | Needs review | Excluded
  research_date TEXT,
  parent_entity_id INTEGER REFERENCES entities(id),   -- parent/subsidiary link (parent_company)
  created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS entities_domain ON entities(domain);
CREATE INDEX IF NOT EXISTS entities_register ON entities(register_court, register_number);
CREATE TABLE IF NOT EXISTS entity_candidates (   -- which candidates were merged into an entity
  entity_id INTEGER NOT NULL REFERENCES entities(id),
  candidate_id TEXT NOT NULL,
  merge_reason TEXT,                 -- register | legal_name | domain | brand | branch | redirect
  PRIMARY KEY (entity_id, candidate_id)
);
CREATE TABLE IF NOT EXISTS pages (
  id TEXT PRIMARY KEY,               -- ident(entity_id, url)
  entity_id INTEGER NOT NULL,
  url TEXT NOT NULL,
  kind TEXT,                         -- reserved slot / kind: impressum | kontakt | about | services | referenzen | partner | portal | karriere | downloads | pdf | home | other | search
  fetched_at TEXT, status INTEGER, content_hash TEXT,
  page_date TEXT, page_date_source TEXT,
  blocks_json TEXT,                  -- JSON list of {"id": "b0", "text": "..."}
  robots_skip INTEGER DEFAULT 0      -- 1 = not fetched because of robots.txt (logged, no text)
);
CREATE INDEX IF NOT EXISTS pages_entity ON pages(entity_id);
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY,
  entity_id INTEGER NOT NULL,
  field TEXT NOT NULL,               -- field name from fields.json
  value TEXT,                        -- normalised value as text (multi-values joined with ';')
  status TEXT NOT NULL,              -- found | unknown | no | historical | rejected
  url TEXT, block_id TEXT, quote TEXT,
  as_of TEXT,                        -- page/evidence date: YYYY-MM-DD or year
  confidence TEXT,                   -- high | medium | low
  reason TEXT,                       -- why rejected / unknown / review note
  pass TEXT,                         -- identity | scale | services | hardware | software | financial | gap | code | manual
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS facts_entity ON facts(entity_id, field);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, step TEXT, entity_id TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL,
  tool_calls INTEGER DEFAULT 0       -- web searches inside the call
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, step TEXT, started_at TEXT, ended_at TEXT, counts_json TEXT
);
CREATE TABLE IF NOT EXISTS samples (             -- pilot cohorts: which entities/candidates belong to which sample
  sample TEXT NOT NULL,              -- e.g. pilot_states, pilot_entities
  entity_id INTEGER,                 -- entities.id (research pilot) ...
  candidate_id TEXT,                 -- ... or candidates.id (discovery pilot)
  stratum TEXT,                      -- big_group | nationwide | regional | local | partner_sheet ...
  answer_key INTEGER DEFAULT 0,      -- 1 = hand-filled answer key entity
  note TEXT,
  added_at TEXT,
  PRIMARY KEY (sample, entity_id, candidate_id)
);
'''

TABLES = ('candidates', 'candidate_sources', 'entities', 'entity_candidates', 'pages', 'facts', 'usage',
          'runs', 'samples')


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or core.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=600)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA busy_timeout=600000')
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript(SCHEMA)
    db.commit()
    return db


def next_target_id(db: sqlite3.Connection) -> str:
    """Next stable ID MD-001, MD-002, ... Never reuses an ID (excluded entities keep theirs)."""
    n = db.execute("SELECT COALESCE(MAX(CAST(SUBSTR(target_id,4) AS INTEGER)),0) FROM entities").fetchone()[0]
    return f'MD-{n + 1:03d}'


def start_run(db: sqlite3.Connection, step: str) -> str:
    rid = core.ident(step, core.now(), id(db))
    with core.write_lock:
        db.execute('INSERT INTO runs(id, step, started_at) VALUES(?,?,?)', (rid, step, core.now()))
        db.commit()
    return rid


def end_run(db: sqlite3.Connection, run_id: str, counts: dict | None = None) -> None:
    with core.write_lock:
        db.execute('UPDATE runs SET ended_at=?, counts_json=? WHERE id=?', (core.now(), core.jdump(counts or {}), run_id))
        db.commit()
