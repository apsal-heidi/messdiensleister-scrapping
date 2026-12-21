from ma_pipeline import crawl as c, db as dbm


def test_classify_reserved_kinds():
    cases = {('https://x.de/impressum', 'Impressum'): 'impressum',
             ('https://x.de/kontakt', 'Kontakt'): 'kontakt',
             ('https://x.de/ueber-uns', 'Über uns'): 'about',
             ('https://x.de/leistungen', 'Leistungen'): 'services',
             ('https://x.de/referenzen', 'Referenzen'): 'referenzen',
             ('https://x.de/partner', 'Partner'): 'partner',
             ('https://x.de/kundenportal', 'Kundenportal'): 'portal',
             ('https://x.de/uvi', 'UVI'): 'portal',
             ('https://x.de/karriere', 'Karriere'): 'karriere',
             ('https://x.de/downloads', 'Downloads'): 'downloads',
             ('https://x.de/datenschutz', 'Datenschutz'): 'skip',
             ('https://x.de/login', 'Login'): 'skip',
             ('https://x.de/datenblatt.pdf', 'Datenblatt Funkzähler'): 'pdf'}
    for (url, text), kind in cases.items():
        assert c.classify_link(url, text) == kind, (url, kind)


def test_reserved_slots_cover_brief_pages():
    assert set(c.RESERVED_SLOTS) == {'impressum', 'kontakt', 'about', 'services', 'referenzen', 'partner',
                                     'portal', 'karriere', 'downloads'}
    assert c.MAX_PAGES == 25


def test_html_to_blocks_and_store(tmp_path):
    html = '<html><body><h1>Muster Messdienst GmbH</h1><p>Wir bieten Heizkostenabrechnung. ' \
           'Tel: <a href="tel:+4930123456">030 123456</a></p></body></html>'
    blocks = c.html_to_blocks(html)
    assert blocks and blocks[0]['id'] == 'b0'
    db = dbm.connect(tmp_path / 'm.sqlite')
    page = c.Page(url='https://x.de/impressum', kind='impressum', status=200, fetched_at='2026-12-21T00:00:00',
                  blocks=blocks)
    assert c.store_pages(db, 1, [page]) == 1
    assert c.store_pages(db, 1, [page]) == 1                          # idempotent
    assert db.execute('SELECT COUNT(*) FROM pages').fetchone()[0] == 1
    assert c.store_robots_skips(db, 1, ['https://x.de/private']) == 1
    assert db.execute('SELECT COUNT(*) FROM pages WHERE robots_skip=1').fetchone()[0] == 1
    loaded = c.load_blocks(db, 1)
    assert len(loaded) == 1 and loaded[0]['blocks'] == blocks          # robots skip excluded
