"""Shared core: paths, config, OpenAI client, usage/cost logging with a hard budget guard, small helpers.

Trimmed copy of ../lead-scraper core.py (not imported). The OpenAI key is read from a file by path
and is never printed, logged or copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'                                   # git-ignored
CACHE = DATA / 'cache'
OUT = DATA / 'out'
REPORTS = ROOT / 'reports'
TEMPLATE = DATA / 'template' / 'Heidi_Systems_MA_Metering_Providers.xlsx'
DB_PATH = Path(os.environ.get('MA_DB', DATA / 'ma.sqlite'))
OPENAI_KEY_FILE = Path(os.environ.get('OPENAI_KEY_FILE',
                                      '/home/apsal/workspace/heidi-systems/lead-scraper/openai.key'))

# models are config values
EXTRACT_MODEL = os.environ.get('MA_EXTRACT_MODEL', 'gpt-5.4-mini')
SMALL_MODEL = os.environ.get('MA_SMALL_MODEL', 'gpt-5.4-nano')
SEARCH_MODEL = os.environ.get('MA_SEARCH_MODEL', 'gpt-5.4-mini')
BUDGET_USD = float(os.environ.get('MA_BUDGET_USD', '25'))   # hard cap on sum(usage.cost_usd)

UA = 'HeidiMARresearch/0.1 (public company information; contact via heidisystems.com)'


class BudgetExceeded(RuntimeError):
    """Raised before a model call when logged spend has reached the budget."""


# ---------------------------------------------------------------- schema lives in db.py; connect() is re-exported there
def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


def ident(*parts: str) -> str:
    return digest('|'.join(str(p) for p in parts))[:20]


def norm(s: str | None) -> str:
    return ' '.join(unicodedata.normalize('NFKC', s or '').split())


def digits(s: str | None) -> str:
    return re.sub(r'\D', '', s or '')


def phone_key(p: str | None) -> str:
    """Comparable German phone key: national digits, country code dropped to a leading 0 ('' if < 6 digits)."""
    d = re.sub(r'^(0049|49)0*', '0', digits(p))
    return d if len(d) >= 6 else ''


def domain(url: str | None) -> str:
    """Host of a URL / bare host, lower-case, without 'www.'."""
    u = (url or '').strip()
    if not u:
        return ''
    if '://' not in u:
        u = 'https://' + u
    return (urlsplit(u).hostname or '').lower().removeprefix('www.')


def jdump(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True)


def rows(db: sqlite3.Connection, sql: str, args=()) -> list[dict]:
    return [dict(r) for r in db.execute(sql, args)]


def atomic_write(path: Path, data: str | bytes) -> None:
    """Write via a temp file unique to process and thread, then rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    if isinstance(data, bytes):
        tmp.write_bytes(data)
    else:
        tmp.write_text(data, encoding='utf-8')
    tmp.replace(path)


# ---------------------------------------------------------------- OpenAI client
def read_key(path: Path) -> str:
    """Read an API key from a file. Never print or log the value."""
    return path.read_text().strip()


def openai_client():
    from openai import OpenAI, Timeout
    t = float(os.environ.get('MA_OPENAI_TIMEOUT', '300'))
    # max_retries=0: with_retry below is the only retry layer
    return OpenAI(api_key=read_key(OPENAI_KEY_FILE), max_retries=0, timeout=Timeout(t, connect=10.0))


# ---------------------------------------------------------------- retries
RETRY_ATTEMPTS = 5
RETRY_BASE = 1.0
RETRY_MAX_DELAY = 60.0
_TRANSIENT_NAMES = {'APITimeoutError', 'APIConnectionError', 'Timeout', 'ReadTimeout', 'ConnectTimeout',
                    'ConnectionError', 'RemoteProtocolError', 'ReadError', 'ConnectError'}


def is_transient(e: Exception) -> bool:
    """429, 5xx, timeouts and connection errors; every other 4xx is final."""
    status = getattr(e, 'status_code', None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    return isinstance(e, (TimeoutError, ConnectionError)) or type(e).__name__ in _TRANSIENT_NAMES


def retry_after(e: Exception) -> float | None:
    h = getattr(getattr(e, 'response', None), 'headers', None) or {}
    try:
        if h.get('retry-after-ms'):
            return float(h['retry-after-ms']) / 1000
        if h.get('retry-after'):
            return float(h['retry-after'])
    except (TypeError, ValueError):
        pass
    return None


def with_retry(fn, *args, attempts: int = RETRY_ATTEMPTS, sleep=None, **kw):
    for n in range(attempts):
        try:
            return fn(*args, **kw)
        except BudgetExceeded:
            raise
        except Exception as e:  # noqa: BLE001
            if n == attempts - 1 or not is_transient(e):
                raise
            delay = retry_after(e)
            if delay is None:
                delay = RETRY_BASE * 2 ** n * (1 + random.random() / 2)
            (sleep or time.sleep)(min(delay, RETRY_MAX_DELAY))


# ---------------------------------------------------------------- cost + budget guard
# USD per 1M tokens (input, output), copied from lead-scraper core.PRICES.
PRICES = {'gpt-5.4-mini': (0.75, 4.50), 'gpt-5.4-nano': (0.20, 1.25), 'gpt-6-luna': (0.10, 0.50)}
SEARCH_CALL_USD = 0.01          # one web_search tool call
BATCH_FACTOR = 0.5              # Batch API: half price (steps ending in '_batch')


def cost_usd(model: str, inp: int, out: int, tool_calls: int = 0) -> float:
    pin, pout = PRICES.get(model, PRICES['gpt-5.4-mini'])      # unknown model: priced as mini (safe side)
    return (inp * pin + out * pout) / 1e6 + tool_calls * SEARCH_CALL_USD


write_lock = threading.RLock()          # WAL = one writer; short writes from threads take this lock


def total_spend(db: sqlite3.Connection) -> float:
    return float(db.execute('SELECT COALESCE(SUM(cost_usd),0) FROM usage').fetchone()[0])


def check_budget(db: sqlite3.Connection, budget: float | None = None) -> float:
    """Call before EVERY model call. Raises BudgetExceeded if sum(usage.cost_usd) >= budget
    (env MA_BUDGET_USD, default 25). Returns the spend so far."""
    budget = BUDGET_USD if budget is None else budget
    spent = total_spend(db)
    if spent >= budget:
        raise BudgetExceeded(f'budget ${budget:.2f} reached (spent ${spent:.2f}); raise MA_BUDGET_USD to continue')
    return spent


def log_usage(db: sqlite3.Connection, step: str, entity_id: str | None, model: str, usage, tool_calls: int = 0) -> float:
    """Record token usage of an OpenAI response (response.usage) and its cost. Returns cost in USD."""
    if usage is None:
        return 0.0
    inp = getattr(usage, 'input_tokens', None) or getattr(usage, 'prompt_tokens', 0) or 0
    out = getattr(usage, 'output_tokens', None) or getattr(usage, 'completion_tokens', 0) or 0
    cost = cost_usd(model, inp, out, tool_calls) * (BATCH_FACTOR if step.endswith('_batch') else 1)
    with write_lock:
        db.execute('INSERT INTO usage(at,step,entity_id,model,input_tokens,output_tokens,cost_usd,tool_calls) '
                   'VALUES(?,?,?,?,?,?,?,?)', (now(), step, entity_id, model, inp, out, cost, tool_calls))
        db.commit()
    return cost


def create_response(db: sqlite3.Connection, client, step: str, entity_id: str | None = None, **body):
    """THE way to call OpenAI (Responses API): budget check -> call with retries -> usage logged.
    Web-search calls are counted from response.output items of type 'web_search_call'."""
    check_budget(db)
    resp = with_retry(client.responses.create, **body)
    tools = sum(1 for it in (getattr(resp, 'output', None) or []) if getattr(it, 'type', '') == 'web_search_call')
    log_usage(db, step, entity_id, body.get('model', EXTRACT_MODEL), getattr(resp, 'usage', None), tools)
    return resp


def usage_summary(db: sqlite3.Connection) -> list[dict]:
    return rows(db, 'SELECT step, model, COUNT(*) calls, SUM(input_tokens) input_tokens, SUM(output_tokens) output_tokens, '
                    'SUM(tool_calls) tool_calls, ROUND(SUM(cost_usd),4) cost_usd FROM usage GROUP BY step, model ORDER BY cost_usd DESC')
