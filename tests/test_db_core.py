import sqlite3
from types import SimpleNamespace

import pytest

from ma_pipeline import core, db as dbm


@pytest.fixture
def db(tmp_path):
    return dbm.connect(tmp_path / 'ma.sqlite')


def test_init_idempotent(tmp_path):
    p = tmp_path / 'x.sqlite'
    dbm.connect(p).close()
    d = dbm.connect(p)                      # second time: no error
    names = {r[0] for r in d.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(dbm.TABLES) <= names
    assert d.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert d.execute('PRAGMA busy_timeout').fetchone()[0] > 0


def test_target_id_unique_and_stable(db):
    assert dbm.next_target_id(db) == 'MD-001'
    db.execute("INSERT INTO entities(target_id,name) VALUES('MD-001','A GmbH')")
    db.execute("INSERT INTO entities(target_id,name,eligibility) VALUES('MD-002','B GmbH','excluded')")
    assert dbm.next_target_id(db) == 'MD-003'      # excluded entities keep their ID
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO entities(target_id,name) VALUES('MD-001','dup')")


def test_candidate_many_sources(db):
    db.execute("INSERT INTO candidates(id,name) VALUES('c1','X')")
    db.executemany('INSERT INTO candidate_sources(candidate_id,source,source_url) VALUES(?,?,?)',
                   [('c1', 'deumess', 'u1'), ('c1', 'overture', 'u2')])
    assert db.execute('SELECT COUNT(*) FROM candidate_sources WHERE candidate_id=?', ('c1',)).fetchone()[0] == 2


def test_cost_usd():
    assert core.cost_usd('gpt-5.4-mini', 1_000_000, 1_000_000) == pytest.approx(5.25)
    assert core.cost_usd('unknown-model', 1_000_000, 0) == pytest.approx(0.75)
    assert core.cost_usd('gpt-5.4-mini', 0, 0, 3) == pytest.approx(0.03)


def test_usage_logging_and_budget_guard(db, monkeypatch):
    usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=0)
    cost = core.log_usage(db, 'test', None, 'gpt-5.4-mini', usage)
    assert cost == pytest.approx(0.75)
    assert core.total_spend(db) == pytest.approx(0.75)
    assert core.check_budget(db, 1.0) == pytest.approx(0.75)         # below budget: fine
    with pytest.raises(core.BudgetExceeded):
        core.check_budget(db, 0.75)                                   # at budget: stop
    monkeypatch.setattr(core, 'BUDGET_USD', 0.5)
    with pytest.raises(core.BudgetExceeded):
        core.check_budget(db)


def test_create_response_stops_before_calling(db, monkeypatch):
    monkeypatch.setattr(core, 'BUDGET_USD', 0.0)
    called = []
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: called.append(kw)))
    with pytest.raises(core.BudgetExceeded):
        core.create_response(db, client, 'step', None, model='gpt-5.4-mini', input='x')
    assert not called                                                 # no model call was made


def test_create_response_logs_usage(db, monkeypatch):
    monkeypatch.setattr(core, 'BUDGET_USD', 10.0)
    resp = SimpleNamespace(usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
                           output=[SimpleNamespace(type='web_search_call')])
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: resp))
    core.create_response(db, client, 'discover', 'e1', model='gpt-5.4-mini', input='x')
    r = db.execute('SELECT step, entity_id, tool_calls, cost_usd FROM usage').fetchone()
    assert (r[0], r[1], r[2]) == ('discover', 'e1', 1) and r[3] > 0.01


def test_key_never_in_repr():
    assert 'sk-' not in repr(core.OPENAI_KEY_FILE)
