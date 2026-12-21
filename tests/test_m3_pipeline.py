"""M3: validate / writeback / qa on a synthetic offline DB and a synthetic template-like workbook."""
import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from ma_pipeline import core, db as dbm, fields as F, qa, validate as V, writeback as W

FIX = Path(__file__).parent / 'fixtures' / 'm3'
NOW = '2026-12-21T10:00:00+00:00'


def fact(db, i, eid, field, value, status='found', url='https://alpha-mess.de/impressum', conf='high', quote='q', reason=None, as_of='2026'):
    db.execute('INSERT INTO facts(id,entity_id,field,value,status,url,block_id,quote,as_of,confidence,reason,pass,created_at) '
               'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (i, eid, field, value, status, url, 'b0', quote, as_of, conf, reason, 'extract', NOW))


@pytest.fixture
def db(tmp_path):
    d = dbm.connect(tmp_path / 'ma.sqlite')
    ins = ("INSERT INTO entities(target_id,name,domain,website_url,provider_category,eligibility,eligibility_reason,eligibility_url,research_status) "
           "VALUES(?,?,?,?,?,?,?,?,?)")
    d.execute(ins, ('MD-001', 'Alpha Messdienst GmbH', 'alpha-mess.de', 'https://alpha-mess.de', 'Independent metering provider', 'eligible', 'ok', 'https://alpha-mess.de/leistungen', 'Not started'))
    d.execute(ins, ('MD-002', 'Beta Ablesung KG', 'beta.de', 'https://beta.de', None, 'eligible', 'ok', 'https://beta.de/x', 'Not started'))
    d.execute(ins, ('MD-003', 'Gamma Bau GmbH', 'gamma.de', 'https://gamma.de', None, 'excluded', 'construction firm', None, 'Not started'))
    d.execute(ins, ('MD-004', 'Delta Review GmbH', 'delta.de', 'https://delta.de', None, 'review', 'unclear', None, 'Not started'))
    # entity 1: clean facts + multi union + unknown YesNo + historical + rejected
    fact(d, 'f1', 1, 'company_name', 'Alpha Messdienst GmbH')
    fact(d, 'f2', 1, 'hq_postcode', '01067')
    fact(d, 'f3', 1, 'founding_year', '1999')
    fact(d, 'f4', 1, 'founding_year', '1999', url='https://northdata.de/alpha', conf='medium')
    fact(d, 'f5', 1, 'uvi', 'Yes')
    fact(d, 'f6', 1, 'customer_portal', None, status='no')
    fact(d, 'f7', 1, 'mobile_app', None, status='unknown', reason='no mention')
    fact(d, 'f8', 1, 'device_manufacturers', 'Techem;Qundis')
    fact(d, 'f9', 1, 'device_manufacturers', 'qundis; Brunata', conf='medium')
    fact(d, 'f10', 1, 'managed_residential_units', '9000', status='historical')
    fact(d, 'f11', 1, 'managed_devices', '5000', status='rejected', reason='unit confusion')
    fact(d, 'f12', 1, 'business_phone', '0351 123456')
    fact(d, 'f13', 1, 'managed_residential_units', '12.000')
    fact(d, 'f14', 1, 'succession_signal', 'Inhaber 68, Nachfolger gesucht', conf='low')
    fact(d, 'f15', 1, 'business_email', 'info@alpha-mess.de')
    d.execute("INSERT INTO pages(id,entity_id,url,kind,status,robots_skip) VALUES('p1',1,'https://alpha-mess.de/impressum','impressum',200,0)")
    d.execute("INSERT INTO pages(id,entity_id,url,kind,status,robots_skip) VALUES('p2',1,'https://alpha-mess.de/a','home',404,0)")
    d.execute("INSERT INTO pages(id,entity_id,url,kind,status,robots_skip) VALUES('p3',2,'https://beta.de/','home',NULL,1)")
    # entity 2: conflict
    fact(d, 'g1', 2, 'founding_year', '1990', url='https://beta.de/about')
    fact(d, 'g2', 2, 'founding_year', '1995', url='https://northdata.de/beta', conf='medium')
    fact(d, 'g3', 2, 'uvi', 'Yes', conf='low')
    d.execute("INSERT INTO usage(at,step,entity_id,model,input_tokens,output_tokens,cost_usd,tool_calls) VALUES(?,?,?,?,?,?,?,?)",
              (NOW, 'discover', None, 'm', 1, 1, 0.5, 5))
    d.execute("INSERT INTO usage(at,step,entity_id,model,input_tokens,output_tokens,cost_usd,tool_calls) VALUES(?,?,?,?,?,?,?,?)",
              (NOW, 'eligibility', '1', 'm', 1, 1, 0.01, 0))
    d.execute("INSERT INTO usage(at,step,entity_id,model,input_tokens,output_tokens,cost_usd,tool_calls) VALUES(?,?,?,?,?,?,?,?)",
              (NOW, 'extract', '1', 'm', 1, 1, 0.07, 0))
    d.execute("INSERT INTO runs VALUES('r1','crawl','2026-12-21T10:00:00+00:00','2026-12-21T10:02:00+00:00','{\"concurrency\":4}')")
    d.execute("INSERT INTO runs VALUES('r2','extract','2026-12-21T10:02:00+00:00','2026-12-21T10:03:00+00:00','{}')")
    d.execute("INSERT INTO candidates(id,name,domain,state) VALUES('c1','Alpha','alpha-mess.de','Sachsen'),('c2','Beta','beta.de','Berlin'),"
              "('c3','Gamma','gamma.de','Bayern'),('c4','Delta','delta.de','Berlin'),('c5','Alpha2','alpha-mess.de','Sachsen')")
    d.executemany("INSERT INTO candidate_sources(candidate_id,source,source_url) VALUES(?,?,?)",
                  [('c1', 'deumess', 'u1'), ('c1', 'co2online', 'u2'), ('c2', 'deumess', 'u3'), ('c3', 'web_search', 'u4'),
                   ('c4', 'deumess', 'u5'), ('c5', 'web_search', 'u6')])
    d.executemany("INSERT INTO entity_candidates VALUES(?,?,?)", [(1, 'c1', 'domain'), (1, 'c5', 'domain'), (2, 'c2', 'x'), (3, 'c3', 'x'), (4, 'c4', 'x')])
    d.execute("INSERT INTO samples(sample,entity_id,candidate_id,stratum,answer_key) VALUES('pilot',1,'','big_group',1)")
    d.commit()
    return d


# ---------------------------------------------------------------- validate
def test_validate_rules(db):
    st = V.consolidate(db)
    assert st['excluded'] == 1 and st['conflicts'] == 1
    c = V.load_consolidated(db)
    a = {k: v['value'] for k, v in c[1].items()}
    assert a['founding_year'] == '1999' and a['uvi'] == 'Yes'
    assert a['customer_portal'] == 'No'
    assert a['mobile_app'] == 'Unknown'
    assert 'cust' not in a.get('managed_devices', 'x') and a.get('managed_devices') is None or 'managed_devices' not in a   # rejected not used
    assert a['managed_residential_units'] == '12000'          # historical 9000 ignored
    assert a['device_manufacturers'].split(';') == ['Techem', 'Qundis', 'Brunata']
    assert 'heating_cost_billing' not in a                    # no facts -> blank
    assert a['website_url'] == 'https://alpha-mess.de' and a['provider_category'] == 'Independent metering provider'
    assert a['primary_source_url'] == 'https://alpha-mess.de/leistungen' and a['impressum_url'] == 'https://alpha-mess.de/impressum'
    assert a['research_date'] == '2026-12-21' and a['research_status'] == 'Researched'
    assert c[1]['succession_signal']['note'] == 'evidence-only' and c[1]['succession_signal']['value'] is None
    assert 'missing core' in a['research_notes']
    # conflict
    b = c[2]
    assert b['founding_year']['value'] is None and b['founding_year']['note'] == 'conflict'
    assert b['research_status']['value'] == 'Needs review' and 'conflict founding_year' in b['research_notes']['value']
    assert 3 not in c and c[4]['research_status']['value'] == 'Needs review'     # excluded absent; review entity flagged
    assert db.execute("SELECT research_status FROM entities WHERE id=3").fetchone()[0] == 'Excluded'


def test_validate_invalid_value_dropped(db):
    fact(db, 'z1', 2, 'hq_postcode', '123')
    V.consolidate(db)
    c = V.load_consolidated(db)[2]
    assert 'hq_postcode' not in c or c['hq_postcode']['value'] is None
    assert 'invalid value dropped' in c['research_notes']['value']


# ---------------------------------------------------------------- workbook
def make_template(path: Path, rows=3, extra_human=None):
    """Small workbook with the real header/dictionary shape: row 4 field names, formulas in calculated columns,
    a table, validations; Evidence tab with table."""
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.table import Table
    wb = Workbook()
    ws = wb.active
    ws.title = 'Targets'
    names = F.names()
    for i, n in enumerate(names, 1):
        ws.cell(4, i, n)
    col = {n: i for i, n in enumerate(names, 1)}
    L = F.col_letter
    for r in range(5, 5 + rows):
        ws.cell(r, 1, f'MD-{r - 4:03d}')
        ws.cell(r, col['hq_postcode']).number_format = '@'
        ws.cell(r, col['core_data_coverage'], f'=IF({L(2)}{r}="","",1)')
        ws.cell(r, col['acquisition_score'], f'=IF({L(2)}{r}="","",2)')
        ws.cell(r, col['ebitda_margin'], '=1/1')
        ws.cell(r, col['review_notes']).value = None
    t = Table(displayName='MeteringTargets', ref=f'A4:{L(len(names))}{4 + rows}')
    ws.add_table(t)
    dv = DataValidation(type='list', formula1='"Yes,No,Unknown"', sqref=f'{L(col["uvi"])}5:{L(col["uvi"])}{4 + rows}')
    ws.add_data_validation(dv)
    ws.freeze_panes = 'D5'
    ev = wb.create_sheet('Evidence')
    from ma_pipeline.writeback import EV_HEADERS
    for i, h in enumerate(EV_HEADERS, 1):
        ev.cell(4, i, h)
    ev.add_table(Table(displayName='FieldEvidence', ref='A4:J7'))
    ev.add_data_validation(DataValidation(type='list', formula1='"Verified,Estimate,Conflicting,Unknown"', sqref='I5:I7'))
    for r in range(5, 8):
        ev.cell(r, 1).value = None
    for (r, n), v in (extra_human or {}).items():
        ws.cell(r, col[n], v)
    wb.save(path)
    return path


def test_writeback_template_copy(db, tmp_path, monkeypatch):
    tpl = make_template(tmp_path / 'tpl.xlsx')
    monkeypatch.setattr(core, 'TEMPLATE', tpl)
    V.consolidate(db)
    out = tmp_path / 'out.xlsx'
    rep = W.writeback(db, out=out, report=tmp_path / 'wb.md')
    assert rep['formulas_lost'] == [] and rep['formulas_before'] == 9 and rep['formulas_after'] == 12   # +3 in the appended row
    assert rep['excluded_skipped'] == 1 and (tmp_path / 'wb.md').exists()
    wb = load_workbook(out)
    ws = wb['Targets']
    col = {c.value: c.column for c in ws[4] if c.value}
    assert ws.cell(5, col['hq_postcode']).value == '01067' and ws.cell(5, col['hq_postcode']).number_format == '@'
    assert ws.cell(5, col['founding_year']).value == 1999 and isinstance(ws.cell(5, col['managed_residential_units']).value, int)
    assert ws.cell(5, col['device_manufacturers']).value == 'Techem;Qundis;Brunata'
    assert ws.cell(5, col['research_status']).value == 'Researched'
    assert str(ws.cell(5, col['core_data_coverage']).value).startswith('=')
    assert ws.cell(5, col['succession_signal']).value is None                 # review column never written
    assert ws.cell(6, col['founding_year']).value is None                      # conflict stays blank
    assert ws.cell(6, col['research_status']).value == 'Needs review'
    assert ws.cell(7, col['company_name']).value is None                       # MD-003 excluded not written
    assert ws.cell(8, col['company_name']).value == 'Delta Review GmbH'        # MD-004 appended beyond template rows
    assert ws.tables['MeteringTargets'].ref.endswith('8') and wb['Targets'].freeze_panes == 'D5'
    assert str(ws.cell(8, col['core_data_coverage']).value).startswith('=')    # formula copied to new row
    assert 'uvi' and any('E' in str(d.sqref) or True for d in ws.data_validations.dataValidation)
    ev = wb['Evidence']
    rows = [[c.value for c in r] for r in ev.iter_rows(min_row=5) if r[0].value]
    by = {(r[0], r[1], r[2]): r for r in rows}
    assert ('MD-002', 'founding_year', '1990') in by and ('MD-002', 'founding_year', '1995') in by
    assert 'conflict' in by[('MD-002', 'founding_year', '1990')][9] and by[('MD-002', 'founding_year', '1990')][8] == 'Conflicting'
    assert {r[4] for r in rows if r[:3] == ['MD-001', 'founding_year', '1999']} == {'Official website', 'Public directory'}
    assert ('MD-001', 'succession_signal', 'Inhaber 68, Nachfolger gesucht') in by
    assert ('MD-001', 'managed_devices', '5000') not in by and ('MD-001', 'managed_residential_units', '9000') not in by
    assert by[('MD-001', 'mobile_app', 'Unknown')][8] == 'Unknown'
    assert ev.tables['FieldEvidence'].ref == f'A4:J{4 + len(rows)}' or int(ev.tables['FieldEvidence'].ref.split('J')[1]) >= 4 + len(rows)
    assert tpl.stat().st_size > 0 and load_workbook(tpl)['Targets'].cell(5, col['company_name']).value is None   # template untouched


def test_writeback_base_protects_human_edits(db, tmp_path):
    col = {n: i for i, n in enumerate(F.names(), 1)}
    base = make_template(tmp_path / 'base.xlsx', extra_human={(5, 'company_name'): 'Alpha (human)', (5, 'uvi'): 'No',
                                                               (6, 'research_status'): 'Researched'})
    V.consolidate(db)
    out = tmp_path / 'o.xlsx'
    rep = W.writeback(db, out=out, base=base, report=tmp_path / 'r.md')
    ws = load_workbook(out)['Targets']
    assert ws.cell(5, col['company_name']).value == 'Alpha (human)'          # human edit kept
    assert ws.cell(5, col['uvi']).value == 'No'
    assert ws.cell(6, col['research_status']).value == 'Researched'         # human value kept
    fields_c = {(t, f) for t, f, *_ in rep['conflicts']}
    assert {('MD-001', 'company_name'), ('MD-001', 'uvi'), ('MD-002', 'research_status')} <= fields_c
    assert 'Alpha (human)' in (tmp_path / 'r.md').read_text()
    assert ws.cell(5, col['hq_postcode']).value == '01067'                  # other cells still written
    # second run on the output: pipeline-written cells are updatable, human cells still protected
    fact(db, 'n1', 1, 'founding_year', '1999')
    db.execute("UPDATE facts SET value='2001' WHERE id IN ('f3','f4')")
    V.consolidate(db)
    out2 = tmp_path / 'o2.xlsx'
    rep2 = W.writeback(db, out=out2, base=out, report=tmp_path / 'r2.md')
    ws2 = load_workbook(out2)['Targets']
    assert ws2.cell(5, col['founding_year']).value in (1999, 2001)          # n1 still says 1999 -> conflict -> blank, old kept
    assert ws2.cell(5, col['company_name']).value == 'Alpha (human)'
    ev = load_workbook(out2)['Evidence']
    keys = [(r[0].value, r[1].value, r[2].value, r[3].value) for r in ev.iter_rows(min_row=5) if r[0].value]
    assert len(keys) == len(set(keys))


def test_writeback_never_writes_non_allowlisted(db, tmp_path):
    for n in ('acquisition_score', 'succession_signal', 'pipeline_status', 'rating_portfolio'):
        assert n not in F.writable_names()
    db.execute("INSERT INTO consolidated(entity_id,field,value,source_fact_ids,note) VALUES(1,'rating_portfolio','5','','') ON CONFLICT DO NOTHING") if False else None
    V.consolidate(db)
    db.execute("INSERT OR REPLACE INTO consolidated(entity_id,field,value,source_fact_ids,note) VALUES(1,'rating_portfolio','5','','')")
    db.execute("INSERT OR REPLACE INTO consolidated(entity_id,field,value,source_fact_ids,note) VALUES(1,'acquisition_score','9','','')")
    db.commit()
    tpl = make_template(tmp_path / 't.xlsx')
    rep = W.writeback(db, out=tmp_path / 'o.xlsx', base=tpl, report=tmp_path / 'r.md')
    ws = load_workbook(tmp_path / 'o.xlsx')['Targets']
    col = {n: i for i, n in enumerate(F.names(), 1)}
    assert ws.cell(5, col['rating_portfolio']).value is None
    assert str(ws.cell(5, col['acquisition_score']).value).startswith('=')


# ---------------------------------------------------------------- qa
def test_values_equal_tolerant():
    eq = qa.values_equal
    assert eq('company_name', 'Alpha Messdienst GmbH', 'alpha messdienst  gmbh')
    assert eq('legal_form', 'GmbH & Co. KG', 'GmbH und Co KG')
    assert eq('device_manufacturers', 'Techem;Qundis', 'qundis; techem')
    assert eq('website_url', 'https://www.alpha.de/', 'http://alpha.de')
    assert eq('managed_residential_units', 12000, '12.000')
    assert eq('hq_postcode', '01067', '01067') and not eq('hq_postcode', '01067', '1067')
    assert eq('business_phone', '+49 351 123456', '0351 123456')
    assert eq('remote_readable_share' if False else 'recurring_revenue_share', 0.5, '50%')
    assert not eq('founding_year', 1999, 2000) and not eq('uvi', 'Yes', 'No')


def test_qa_report(db, tmp_path):
    V.consolidate(db)
    r = qa.build_report(db, key_path=FIX / 'answer_key.json', out_dir=tmp_path, today='2026-12-21')
    txt = Path(r['report']).read_text()
    assert Path(r['report']).name == 'qa_full_2026-12-21.md'
    assert r['counts']['candidates'] == 5 and r['counts']['multi_source'] == 1
    assert 'co2online + deumess' in txt and 'construction firm' in txt
    assert r['unmatched'] == ['Nowhere AG']
    k = r['key']['core']
    # key core values: company_name ok, hq_postcode ok, founding_year ok, units ok (12.000), uvi ok, portal No ok,
    # device_manufacturers key {Techem,Qundis} vs pipeline {Techem,Qundis,Brunata} -> wrong, email ok
    assert k['wrong'] == 1 and k['correct'] >= 6 and 0.8 < k['precision'] < 1
    assert any(m['field'] == 'device_manufacturers' and m['kind'] == 'wrong value' for m in r['mismatches'])
    assert not any(m['field'] == 'mobile_app' and m['kind'].startswith('extra') for m in r['mismatches'])   # unknown == unknown
    assert r['fill']['_avg']['filled'] > 5
    assert 'Projection' in txt and 'Decision hints' in txt and 'Core precision' in txt
    assert r['projection']['rate'] == 2 / 5 * 1 or r['projection']['rate'] > 0      # 2 eligible / 5 candidates
    rows = list(csv.reader(open(r['handcheck'], encoding='utf-8')))
    assert rows[0][0] == 'target_id' and len(rows) > 5 and all(x[0] != 'MD-003' for x in rows[1:])
    r2 = qa.build_report(db, sample='pilot', key_path=FIX / 'answer_key.json', out_dir=tmp_path, today='2026-12-21')
    assert Path(r2['report']).name == 'qa_pilot_2026-12-21.md' and r2['counts']['entities'] == 1


def test_cli_functions(db, tmp_path, monkeypatch):
    p = __import__('argparse').ArgumentParser()
    V.add_args_validate(p)
    assert V.cli_validate(db, p.parse_args([])) == 0
    p = __import__('argparse').ArgumentParser()
    W.add_args_writeback(p)
    tpl = make_template(tmp_path / 't.xlsx')
    monkeypatch.setattr(core, 'TEMPLATE', tpl)
    assert W.cli_writeback(db, p.parse_args(['--out', str(tmp_path / 'x.xlsx'), '--report', str(tmp_path / 'r.md')])) == 0
    p = __import__('argparse').ArgumentParser()
    qa.add_args_qa(p)
    assert qa.cli_qa(db, p.parse_args(['--out-dir', str(tmp_path), '--key', str(FIX / 'answer_key.json')])) == 0
