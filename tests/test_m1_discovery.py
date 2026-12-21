from ma_pipeline import db as dbm, dedup, discover, eligibility, geo, quotes, sample

CO2 = """Messdienstleister nach PLZ

➔ Deutschlandweit tätige Messdienstleister, verfügbar in allen Postleitzahlbereichen 01xxx bis 99xxx:

         Qivalo GmbH
         Techem GmbH

01xxx: A+S Gesellschaft für Heizkostenmessung und Abrechnung mbH
       Riebesell Mess- und
       Abrechnungsdienst
       EAD Energieabrechnungs-Systeme
       GmbH
       WZS Heizkosten-
       Messdienst.de
       Thura Heizkostenverteiler GmbHWDV/MOLLINÉ GmbH

                                                   Seite 1 von 33
02xxx: Qivalo GmbH
       Riebesell Mess- und Abrechnungsdienst
"""


def test_co2_parser_wraps_glue_and_groups():
    e = discover.parse_co2online_text(CO2)
    keys = set(e)
    assert 'qivalo' in keys and e['qivalo']['nationwide'] and e['qivalo']['plz2'] == ['02']
    assert dedup.name_key('Riebesell Mess- und Abrechnungsdienst') in keys
    assert e[dedup.name_key('Riebesell Mess- und Abrechnungsdienst')]['plz2'] == ['01', '02']
    assert 'ead energieabrechnungs systeme' in keys
    assert dedup.name_key('WZS Heizkosten-Messdienst.de') in keys
    assert 'wdv molline' in keys and dedup.name_key('Thura Heizkostenverteiler GmbH') in keys
    assert 'gmbh' not in keys


def test_name_key_legal_forms_and_aliases():
    assert dedup.name_key('Messcontroll-Gesellschaft Jens E. Albrecht KG') == dedup.name_key('Messcontroll Gesellschaft Jens E. Albrecht')
    assert dedup.name_key('Alphamess GmbH') == dedup.name_key('ALPHAMESS Gmbh') == 'alphamess'
    assert dedup.name_key('Ista Deutschland GmbH') == dedup.name_key('ista') == 'ista deutschland'
    assert dedup.name_key('Skibatron Gesellschaft für Meß- und Abrechnungssysteme mbH') == dedup.name_key('Skibatron')
    assert dedup.name_key('MESHELDEN.com, ein Angebot der aventies GmbH') == dedup.name_key('MESHELDEN.com')
    assert dedup.legal_form('Foo GmbH & Co. KG') == 'GmbH & Co. KG'


def test_domains_and_portals():
    assert dedup.norm_domain('https://www.Firma.de/impressum?x=1') == 'firma.de'
    assert dedup.reg_domain('https://mieter.firma.de/x') == 'firma.de'
    assert dedup.is_portal('https://www.gelbeseiten.de/foo') and dedup.is_portal('northdata.de')
    assert dedup.is_portal('https://www.facebook.com/x') and dedup.is_portal('co2online.de')
    assert not dedup.is_portal('https://www.messdienst-meier.de')


def test_geo():
    assert geo.state_of('10115') == 'Berlin' and geo.state_of('01067') == 'Saxony' and geo.state_of('80331') == 'Bavaria'
    assert geo.canon_state('DE-BY') == 'Bavaria' and geo.canon_state('Sachsen') == 'Saxony'
    assert geo.states_arg('Berlin, Bavaria') == ['Berlin', 'Bavaria']
    assert geo.plz_prefix_states('01') >= {'Saxony'}
    assert geo.state_of('abc') is None


def test_upsert_and_overlap(tmp_path):
    db = dbm.connect(tmp_path / 't.sqlite')
    a, new = discover.upsert_candidate(db, 'Foo Messdienst GmbH', 'co2online', 'u1', raw={'plz2': ['01']})
    b, new2 = discover.upsert_candidate(db, 'FOO Messdienst', 'partner_sheet', 'p1', website='https://foo.de')
    c, _ = discover.upsert_candidate(db, 'Foo Neu GmbH', 'overture', 'o1', website='https://www.foo.de/x', state='Berlin')
    assert new and not new2 and a == b and c != a
    discover.upsert_candidate(db, 'Bar GmbH', 'overture', 'o2', website='https://www.gelbeseiten.de/bar')
    assert db.execute("SELECT website_url FROM candidates WHERE name='Bar GmbH'").fetchone()[0] is None   # portal rejected
    rep = discover.overlap_report(db)
    assert rep['unique_companies'] == 2                      # Foo + Foo Neu share foo.de
    assert rep['per_source']['overture'] == 2 and rep['pairs']['co2online&partner_sheet'] == 1


def test_dedup_incremental_register_merge_and_ids(tmp_path):
    db = dbm.connect(tmp_path / 't.sqlite')
    discover.upsert_candidate(db, 'Alpha Messdienst GmbH', 'co2online', 'u')
    discover.upsert_candidate(db, 'Beta Abrechnung GmbH', 'co2online', 'u', website='https://beta.de')
    discover.upsert_candidate(db, 'Gamma Mess GmbH', 'overture', 'o', website='https://www.beta.de/x')   # same domain, other legal name
    st = dedup.run_dedup(db, log=lambda *_: None)
    assert st['new_entities'] == 3 and st['merged_entities'] == 0
    assert dedup.names_compatible('Delta-t Messdienst GmbH', 'Delta-t Messdienst & Consulting Rudolstadt GmbH')
    assert not dedup.names_compatible('ABM-Energie Service GmbH', 'ABM-Mess Service GmbH')
    ids = [r[0] for r in db.execute('SELECT target_id FROM entities ORDER BY id')]
    assert ids == ['MD-001', 'MD-002', 'MD-003']
    # re-run adds nothing; new candidate gets the next ID
    discover.upsert_candidate(db, 'Delta GmbH', 'overture', 'o2')
    st = dedup.run_dedup(db, log=lambda *_: None)
    assert st['new_entities'] == 1 and db.execute('SELECT target_id FROM entities WHERE name="Delta GmbH"').fetchone()[0] == 'MD-004'
    # after extraction: MD-001 and MD-004 turn out to share a register number -> lower ID survives
    for tid in ('MD-001', 'MD-004'):
        db.execute('UPDATE entities SET register_court=?, register_number=? WHERE target_id=?', ('Amtsgericht München', 'HRB 123456', tid))
    db.commit()
    assert dedup.merge_entities(db, log=lambda *_: None) == 1
    r = db.execute("SELECT eligibility, eligibility_reason, research_status FROM entities WHERE target_id='MD-004'").fetchone()
    assert r[0] == 'excluded' and r[1].startswith('merged into MD-001 (register)') and r[2] == 'Excluded'
    reasons = {x[0] for x in db.execute("SELECT merge_reason FROM entity_candidates WHERE entity_id=(SELECT id FROM entities WHERE target_id='MD-001')")}
    assert 'register' in reasons
    dedup.run_dedup(db, log=lambda *_: None)                  # idempotent; MD-004 is never reused
    assert dbm.next_target_id(db) == 'MD-005'


DEUMESS = '''<div class="col-12 col-md-6 col-lg-4"><div><h3 class="h5-fs mb-0"><a href="?anbieter=M038--standort-55">Delta-t Messdienst &amp; Consulting Rudolstadt GmbH - Außenstelle Jena</a></h3>
<span class="badge bg-secondary me-1">Thüringen</span><p class="text-muted small mb-1">Prüssingstraße 35<br/><strong>07745 Jena</strong></p>
<div><strong>Ansprechpartner:</strong> Frau X</div><a href="https://delta-t.de/" target="_blank">https://delta-t.de/</a></div></div>'''


def test_deumess_parse():
    c = discover.parse_deumess_html(DEUMESS)
    assert len(c) == 1 and c[0]['postcode'] == '07745' and c[0]['city'] == 'Jena' and c[0]['branch']
    assert c[0]['base_name'] == 'Delta-t Messdienst & Consulting Rudolstadt GmbH' and c[0]['website'] == 'https://delta-t.de/'
    assert c[0]['url'].endswith('?anbieter=M038--standort-55') and 'Ansprechpartner' not in str(c[0])


def test_leaddb_stoplist_alias():
    assert 'in_house' in discover.LEADDB_STOP and 'messdienstleister' in discover.LEADDB_STOP
    assert discover.LEADDB_ALIAS['kalo'].startswith('Kalo')


def _refs():
    p = quotes.Page(ref='p1', id='x', url='https://x.de/leistungen', kind='services', page_date=None,
                    blocks={'b1': 'Wir erstellen Heiz- und Betriebskostenabrechnungen und lesen Zähler ab.'}, order=['b1'])
    return {'p1': p}


def _m(**kw):
    d = {'company_status': 'active', 'eligibility': 'eligible', 'provider_category': 'Independent metering provider',
         'reason': 'r', 'evidence_ref': 'p1:b1', 'quote': 'Wir erstellen Heiz- und Betriebskostenabrechnungen',
         'offers_metering': True, 'offers_billing': True, 'part_of_group': ''}
    d.update(kw)
    return d


def test_eligibility_rules():
    d = eligibility.decide('foo', _m(), _refs(), None)
    assert d['eligibility'] == 'eligible' and d['url'] == 'https://x.de/leistungen' and d['quote']
    assert eligibility.decide('foo', _m(quote='erfunden'), _refs(), None)['eligibility'] == 'review'       # no anchor
    assert eligibility.decide('foo', _m(company_status='defunct_or_merged'), _refs(), None)['eligibility'] == 'excluded'
    assert eligibility.decide('foo', _m(offers_metering=False, offers_billing=False), _refs(), None)['eligibility'] == 'review'
    d = eligibility.decide('foo', _m(eligibility='excluded', provider_category='Hardware-only vendor'), _refs(), None)
    assert d['eligibility'] == 'excluded' and d['provider_category'] == 'Hardware-only vendor'
    d = eligibility.decide('techem', None, {}, {'no_website': True})
    assert d['eligibility'] == 'eligible' and d['provider_category'] == 'Group-owned metering provider'
    assert eligibility.decide('foo', None, {}, {'no_website': True})['eligibility'] == 'review'
    assert set(eligibility.OUTPUT_CATEGORIES) == set(__import__('ma_pipeline.fields', fromlist=['x']).field('provider_category')['allowed']) - {'review'}


def test_sample_strata_and_answer_key_seed(tmp_path):
    db = dbm.connect(tmp_path / 't.sqlite')
    discover.upsert_candidate(db, 'Techem GmbH', 'co2online', 'u', raw={'n_plz_groups': 0, 'nationwide': True})
    discover.upsert_candidate(db, 'Lokal Mess GmbH', 'overture', 'o')
    dedup.run_dedup(db, log=lambda *_: None)
    st = sample.pick(db, 's1', 25, log=lambda *_: None)
    assert st['answer_key'] == 10                              # 9 missing ones were added as manual seeds
    assert db.execute("SELECT COUNT(*) FROM candidate_sources WHERE source='answer_key_seed'").fetchone()[0] == 9
    assert sample.stratum_of('Techem GmbH', {'regions': [], 'nationwide': True, 'co2_groups': 0}) == 'big_group'
    assert sample.stratum_of('X', {'regions': ['Ost, Nord, NRW'], 'nationwide': False, 'co2_groups': 0}) == 'regional'
    assert sample.stratum_of('X', {'regions': ['Berlin'], 'nationwide': False, 'co2_groups': 2}) == 'local'
