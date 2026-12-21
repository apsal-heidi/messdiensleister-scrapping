"""M3 / PLAN 3.8: write consolidated values into a COPY of the template workbook (or a human-edited --base).

Rules: allow-list = fields.writable_fields(); formula cells, Calculated/Review/Due diligence/Internal columns
(except research_status) are never touched; a non-empty cell in --base that is not the value this pipeline wrote
last time (table writeback_log) is a human edit and is never overwritten (listed in the writeback report).
Postcodes / phones / register numbers are text cells; numbers numeric; percents decimal; years int.
Evidence tab: one row per fact used or conflicting; the table range and validations are extended as needed.
"""
from __future__ import annotations

import re
import shutil
import sqlite3
from copy import copy
from datetime import date
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from . import core, fields as F, validate as V

HDR = F.TARGETS_HEADER_ROW          # 4
FIRST = HDR + 1                     # 5
EV_HEADERS = ['target_id', 'field_name', 'observed_value', 'source_url', 'source_type', 'evidence_excerpt',
              'as_of_date_or_year', 'retrieved_date', 'confidence', 'review_notes']
LOG_DDL = '''CREATE TABLE IF NOT EXISTS writeback_log (
  target_id TEXT NOT NULL, field TEXT NOT NULL, value TEXT, written_at TEXT, PRIMARY KEY (target_id, field))'''

REGISTER_HOSTS = ('handelsregister.de', 'unternehmensregister.de', 'handelsregisterbekanntmachungen.de')
ANNUAL_HOSTS = ('bundesanzeiger.de',)
ASSOC_HOSTS = ('deumess.de', 'vdmg.de', 'bve-online.de', 'ista-verband.de', 'haus-und-grund.de', 'ivd.net')
DIRECTORY_HOSTS = ('northdata.de', 'co2online.de', 'firmenwissen.de', 'wlw.de', 'gelbeseiten.de', 'dasoertliche.de',
                   'linkedin.com', 'xing.com', 'creditreform.de', 'unternehmen24.info', 'kompass.com', 'europages')


def source_type(url: str | None, dom: str, reason: str = '') -> str:
    """Map a URL to the Evidence 'source_type' dropdown (Official website, Official register, ...)."""
    h = core.domain(url)
    if not h:
        return 'Other'
    if dom and (h == dom or h.endswith('.' + dom)):
        return 'Official website'
    if any(h.endswith(x) for x in REGISTER_HOSTS):
        return 'Official register'
    if any(h.endswith(x) for x in ANNUAL_HOSTS):
        return 'Annual report'
    if any(h.endswith(x) for x in ASSOC_HOSTS):
        return 'Association directory'
    if any(x in h for x in DIRECTORY_HOSTS):
        return 'Public directory'
    return 'Other'


def evidence_confidence(conf: str | None, status: str, conflict: bool) -> str:
    """Evidence dropdown is Verified / Estimate / Conflicting / Unknown."""
    if conflict:
        return 'Conflicting'
    if status == 'unknown':
        return 'Unknown'
    return 'Verified' if conf == 'high' else 'Estimate'


# ---------------------------------------------------------------- cell typing
def cell_value(name: str, text):
    """Typed Python value for a consolidated text value (validated again, so leading zeros stay text)."""
    return F.validate(name, text)


def is_formula(v) -> bool:
    return isinstance(v, str) and v.startswith('=')


def same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    return str(a).strip() == str(b).strip()


# ---------------------------------------------------------------- workbook helpers
def _extend_table(ws, name: str, last_row: int) -> None:
    t = ws.tables[name]
    m = re.fullmatch(r'([A-Z]+)(\d+):([A-Z]+)(\d+)', t.ref)
    if m and int(m.group(4)) < last_row:
        t.ref = f'{m.group(1)}{m.group(2)}:{m.group(3)}{last_row}'
        if t.autoFilter is not None:
            t.autoFilter.ref = t.ref


def _extend_dv(ws, last_row: int) -> None:
    for dv in ws.data_validations.dataValidation:
        new = []
        for rng in str(dv.sqref).split():
            m = re.fullmatch(r'([A-Z]+)(\d+):([A-Z]+)(\d+)', rng)
            if m and int(m.group(2)) == FIRST and int(m.group(4)) < last_row:
                rng = f'{m.group(1)}{m.group(2)}:{m.group(3)}{last_row}'
            new.append(rng)
        dv.sqref = type(dv.sqref)(' '.join(new))


def _copy_row_style(ws, src_row: int, dst_row: int, translate_formulas: bool) -> None:
    for c in ws[src_row]:
        d = ws.cell(dst_row, c.column)
        d._style = copy(c._style)
        if translate_formulas and is_formula(c.value):
            d.value = Translator(c.value, origin=c.coordinate).translate_formula(d.coordinate)


def formula_cells(ws) -> set[str]:
    return {c.coordinate for row in ws.iter_rows(min_row=FIRST) for c in row if is_formula(c.value)}


# ---------------------------------------------------------------- main
def writeback(db: sqlite3.Connection, out: Path | str | None = None, base: Path | str | None = None,
              today: str | None = None, report: Path | str | None = None) -> dict:
    today = today or date.today().isoformat()
    src = Path(base) if base else core.TEMPLATE
    out = Path(out) if out else core.OUT / f'Heidi_Systems_MA_Metering_Providers_{today}.xlsx'
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.resolve() != src.resolve():
        shutil.copyfile(src, out)                     # never modify the template / base itself
    db.execute(LOG_DDL)
    V.ensure_table(db)

    wb = load_workbook(out)
    ws, ev = wb['Targets'], wb['Evidence']
    col = {str(c.value): c.column for c in ws[HDR] if c.value}
    assert list(col) == F.names(), 'Targets row 4 differs from fields.json'
    formulas_before = {c.coordinate for row in ws.iter_rows(min_row=FIRST) for c in row if is_formula(c.value)}
    writable = F.writable_names()

    ids = {str(ws.cell(r, 1).value).strip(): r for r in range(FIRST, ws.max_row + 1) if ws.cell(r, 1).value}
    cons = V.load_consolidated(db)
    ents = {e['id']: e for e in core.rows(db, 'SELECT * FROM entities ORDER BY target_id')}
    log = {(r['target_id'], r['field']): r['value'] for r in core.rows(db, 'SELECT * FROM writeback_log')}

    rep = {'rows': 0, 'cells_written': 0, 'cells_equal': 0, 'excluded_skipped': 0, 'conflicts': [], 'invalid': [],
           'evidence_rows': 0, 'evidence_skipped_dupe': 0, 'out': str(out)}
    last_row = ws.max_row
    tmpl_row = max(FIRST, last_row)

    def row_for(tid: str) -> int:
        nonlocal last_row
        if tid in ids:
            return ids[tid]
        cand = HDR + int(tid[3:])
        r = cand if cand <= ws.max_row and not ws.cell(cand, 1).value else None
        if r is None:
            r = next((x for x in range(FIRST, ws.max_row + 1) if not ws.cell(x, 1).value), None)
        if r is None:
            r = ws.max_row + 1
            _copy_row_style(ws, tmpl_row, r, translate_formulas=True)
            last_row = r
        ws.cell(r, 1).value = tid
        ids[tid] = r
        return r

    new_log: list[tuple] = []
    for eid, ent in ents.items():
        if ent['eligibility'] == 'excluded':
            rep['excluded_skipped'] += 1
            continue
        fs = cons.get(eid)
        if not fs:
            continue
        tid = ent['target_id']
        r = row_for(tid)
        rep['rows'] += 1
        for name, c in fs.items():
            if name not in writable or name == 'target_id' or c['value'] is None or c['note'] == 'evidence-only':
                continue
            try:
                val = cell_value(name, c['value'])
            except F.Invalid as e:
                rep['invalid'].append((tid, name, c['value'], str(e)))
                continue
            cell = ws.cell(r, col[name])
            if is_formula(cell.value):
                continue                                           # never overwrite formulas
            old = cell.value
            if old not in (None, ''):
                if same(old, val):
                    rep['cells_equal'] += 1
                    continue
                if log.get((tid, name)) is None or not same(old, log[(tid, name)]):
                    rep['conflicts'].append((tid, name, old, val))   # human edit wins
                    continue
            cell.value = val
            if name in F.TEXT_ONLY:
                cell.number_format = '@'
            rep['cells_written'] += 1
            new_log.append((tid, name, str(val), core.now()))

    # ---- Evidence
    ev_hdr = [str(c.value) for c in ev[HDR] if c.value]
    assert ev_hdr == EV_HEADERS, f'Evidence header differs: {ev_hdr}'
    next_ev = FIRST
    while next_ev <= ev.max_row and any(ev.cell(next_ev, k).value not in (None, '') for k in (1, 2, 3, 4)):
        next_ev += 1
    existing = {(str(ev.cell(r, 1).value), str(ev.cell(r, 2).value), str(ev.cell(r, 4).value), str(ev.cell(r, 3).value))
                for r in range(FIRST, next_ev)}
    ev_template_row = min(ev.max_row, max(FIRST, next_ev - 1)) if next_ev > FIRST else FIRST
    for eid, ent in ents.items():
        if ent['eligibility'] == 'excluded' or eid not in cons:
            continue
        dom = ent['domain'] or core.domain(ent['website_url'])
        for name, c in cons[eid].items():
            if not c['source_fact_ids']:
                continue
            conflict = c['note'] == 'conflict'
            for fid in c['source_fact_ids'].split(','):
                f = db.execute('SELECT * FROM facts WHERE id=?', (fid,)).fetchone()
                if f is None:
                    continue
                f = dict(f)
                obs = 'No' if f['status'] == 'no' else ('Unknown' if f['status'] == 'unknown' else f['value'])
                key = (ent['target_id'], name, str(f['url'] or ''), str(obs))
                if key in existing:
                    rep['evidence_skipped_dupe'] += 1
                    continue
                existing.add(key)
                notes = []
                if conflict:
                    notes.append('conflict')
                if c['note'] == 'evidence-only':
                    notes.append('suggested evidence, not written to Targets; human review')
                if f['status'] == 'unknown' and f.get('reason'):
                    notes.append(str(f['reason']))
                if f['status'] == 'found' and f.get('reason'):
                    notes.append(str(f['reason']))
                row = [ent['target_id'], name, obs, f['url'], source_type(f['url'], dom),
                       (f['quote'] or '')[:1000], f['as_of'], str(f['created_at'] or today)[:10],
                       evidence_confidence(f['confidence'], f['status'], conflict), '; '.join(notes) or None]
                if next_ev > ev.max_row:
                    _copy_row_style(ev, ev_template_row, next_ev, translate_formulas=False)
                for k, v in enumerate(row, 1):
                    ev.cell(next_ev, k).value = v
                next_ev += 1
                rep['evidence_rows'] += 1
    _extend_table(ws, 'MeteringTargets', last_row)
    _extend_dv(ws, last_row)
    _extend_table(ev, 'FieldEvidence', max(next_ev - 1, ev.max_row))
    _extend_dv(ev, max(next_ev - 1, ev.max_row))
    wb.save(out)

    with core.write_lock:
        db.executemany('INSERT INTO writeback_log(target_id, field, value, written_at) VALUES(?,?,?,?) '
                       'ON CONFLICT(target_id, field) DO UPDATE SET value=excluded.value, written_at=excluded.written_at', new_log)
        db.commit()

    rep.update(verify(out, formulas_before, rows=rep['rows']))
    rp = Path(report) if report else core.REPORTS / f'writeback_{today}.md'
    write_report(rp, rep)
    rep['report'] = str(rp)
    return rep


def verify(path: Path, formulas_before: set[str], rows: int = 0) -> dict:
    """Reopen the saved file; every formula present in the source must still be a formula."""
    wb = load_workbook(path)
    ws = wb['Targets']
    after = formula_cells(ws)
    lost = sorted(formulas_before - after)
    res = {'formulas_before': len(formulas_before), 'formulas_after': len(after), 'formulas_lost': lost[:20],
           'tables': {n: s.tables[n].ref for s in wb for n in s.tables},
           'validations_targets': len(ws.data_validations.dataValidation),
           'recalc': recalc_check(path)}
    return res


def recalc_check(path: Path) -> str:
    """Optional: recalculate a COPY with LibreOffice (if installed) to check formulas compute. Never touches `path`."""
    import subprocess
    import tempfile
    exe = shutil.which('soffice') or shutil.which('libreoffice')
    if not exe:
        return 'skipped (LibreOffice not installed)'
    with tempfile.TemporaryDirectory() as d:
        cp = Path(d) / 'copy.xlsx'
        shutil.copyfile(path, cp)
        outdir = Path(d) / 'out'
        try:
            subprocess.run([exe, '--headless', '--convert-to', 'xlsx', '--outdir', str(outdir), str(cp)],
                           check=True, capture_output=True, timeout=180)
            wb = load_workbook(outdir / 'copy.xlsx', data_only=True)
            errs = [c.coordinate for row in wb['Targets'].iter_rows(min_row=FIRST) for c in row
                    if isinstance(c.value, str) and c.value.startswith('#')]
            return 'ok' if not errs else f'formula errors in {errs[:10]}'
        except Exception as e:  # noqa: BLE001
            return f'failed: {type(e).__name__}'


def write_report(path: Path, rep: dict) -> None:
    L = [f'# Writeback report {date.today().isoformat()}', '',
         f"- output: `{rep['out']}`", f"- Targets rows written: {rep['rows']} (excluded skipped: {rep['excluded_skipped']})",
         f"- cells written: {rep['cells_written']}, already equal: {rep['cells_equal']}",
         f"- evidence rows appended: {rep['evidence_rows']} (duplicates skipped: {rep['evidence_skipped_dupe']})",
         f"- formulas before/after: {rep.get('formulas_before')}/{rep.get('formulas_after')}, lost: {rep.get('formulas_lost')}",
         f"- tables: {rep.get('tables')}", f"- LibreOffice recalc: {rep.get('recalc')}", '']
    L.append(f"## Human-edited cells kept (pipeline value not written): {len(rep['conflicts'])}")
    L += ['', '| target_id | field | workbook value | pipeline value |', '|---|---|---|---|']
    L += [f'| {t} | {f} | {o} | {n} |' for t, f, o, n in rep['conflicts']]
    L += ['', f"## Invalid values not written: {len(rep['invalid'])}", '']
    L += [f'- {t} {f} {v!r}: {e}' for t, f, v, e in rep['invalid']]
    core.atomic_write(path, '\n'.join(L) + '\n')


# ---------------------------------------------------------------- CLI
def add_args_writeback(p) -> None:
    p.add_argument('--out', help='output .xlsx (default data/out/Heidi_Systems_MA_Metering_Providers_<date>.xlsx)')
    p.add_argument('--base', help='existing (human-edited) workbook to upsert into instead of the template')
    p.add_argument('--report', help='writeback report path (default reports/writeback_<date>.md)')


def cli_writeback(db, args) -> int:
    if not V.load_consolidated(db):
        print('consolidated is empty: running validate first')
        V.consolidate(db)
    rep = writeback(db, out=getattr(args, 'out', None), base=getattr(args, 'base', None), report=getattr(args, 'report', None))
    print(f"writeback: {rep['rows']} rows, {rep['cells_written']} cells, {rep['evidence_rows']} evidence rows, "
          f"{len(rep['conflicts'])} human-edit conflicts, formulas lost: {len(rep['formulas_lost'])} -> {rep['out']}")
    print('report:', rep['report'])
    return 1 if rep['formulas_lost'] else 0
