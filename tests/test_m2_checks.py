import pytest

from ma_pipeline import checks, fields as F, prompts


def ok(field, value, quote, **kw):
    return checks.check_value(field, value, quote, **kw)[0]


def rej(field, value, quote, **kw):
    with pytest.raises(checks.Reject):
        checks.check_value(field, value, quote, **kw)


# ---- schema generation
def test_groups_are_public_only_and_disjoint():
    prompts.check_groups()
    assert 'annual_revenue_eur' in prompts.GROUPS['financial']
    assert 'company_name' in prompts.GROUPS['identity']


def test_schema_types_and_enums():
    s = prompts.schema(['uvi', 'managed_devices', 'coverage_scope', 'device_manufacturers', 'founding_year'])
    assert s['additionalProperties'] is False and set(s['required']) == set(s['properties'])
    uvi = s['properties']['uvi']['anyOf'][0]['properties']
    assert uvi['value']['enum'] == ['Yes', 'No']                       # Unknown is never a model answer
    dev = s['properties']['managed_devices']['anyOf'][0]['properties']
    assert dev['value']['type'] == 'integer' and dev['scope']['enum'] == ['company', 'group', 'region']
    assert s['properties']['coverage_scope']['anyOf'][0]['properties']['value']['enum'] == ['Regional', 'Multi-regional', 'Nationwide']
    assert s['properties']['device_manufacturers']['type'] == 'array'
    assert 'scope' not in s['properties']['founding_year']['anyOf'][0]['properties']


# ---- numbers and units
def test_units():
    assert ok('managed_residential_units', 50000, 'Wir betreuen über 50.000 Wohnungen in Hessen.', scope='company') == 50000
    rej('managed_residential_units', 50000, 'Wir lesen 50.000 Zähler ab.', scope='company')
    rej('managed_residential_units', 900, 'Wir verwalten 900 Stellplätze.', scope='company')
    rej('managed_residential_units', 900, 'Wir betreuen 900 Wohn- und Gewerbeeinheiten.', scope='company')
    assert ok('managed_devices', 120000, 'Über 120.000 Geräte im Bestand', scope='company') == 120000
    assert ok('managed_properties', 800, '800 Liegenschaften werden betreut', scope='company') == 800
    assert ok('customers_count', 1200, '1.200 Kunden vertrauen uns', scope='company') == 1200
    assert ok('managed_devices', 2500000, 'rund 2,5 Mio. Zähler', scope='company') == 2500000


def test_scope_and_number_anchoring():
    rej('managed_residential_units', 50000, '50.000 Wohnungen', scope='group')
    rej('managed_residential_units', 50000, '50.000 Wohnungen')                 # scope missing
    rej('managed_residential_units', 40000, '50.000 Wohnungen', scope='company')  # number not in quote
    rej('managed_devices', 300, '300 Rauchwarnmelder installiert', scope='company')  # smoke detector is no meter
    _, note = checks.check_value('managed_residential_units', 10000, 'ca. 10.000 Wohnungen', scope='company')
    assert 'approximate' in note


def test_year_date_revenue():
    assert ok('founding_year', 1998, 'Gegründet 1998 in Bremen') == 1998
    rej('founding_year', 1998, 'Wir sind in 1998 Wohnungen tätig')                # no founding cue
    rej('founding_year', 1999, 'seit 1998 am Markt')
    assert ok('founding_date', '1998-03-01', 'gegründet am 01.03.1998') == '1998-03-01'
    assert ok('annual_revenue_eur', 12300000, 'Umsatz 2024: 12,3 Mio. Euro', scope='company') == 12300000
    rej('annual_revenue_eur', 12300000, 'EBITDA 12,3 Mio. Euro', scope='company')


# ---- Yes / No semantics
def test_yes_no():
    assert ok('smoke_detector_service', 'Yes', 'Wir installieren Rauchwarnmelder.') == 'Yes'
    rej('smoke_detector_service', 'Yes', 'Wir installieren Heizkostenverteiler.')
    rej('smoke_detector_service', 'No', 'Wir installieren Rauchwarnmelder.')       # No needs a negation
    assert ok('smoke_detector_service', 'No', 'Rauchwarnmelder bieten wir nicht an.') == 'No'
    rej('smoke_detector_service', 'Yes', 'Rauchwarnmelder bieten wir nicht an.')
    assert ok('smoke_detector_service', 'Yes', 'Wir übernehmen nicht nur die Installation, sondern auch die Inspektion von Rauchwarnmeldern') == 'Yes'
    rej('in_house_installation', 'Yes', 'Wir bieten Montage und Installation der Zähler an.')
    assert ok('in_house_installation', 'Yes', 'Die Montage erfolgt durch unsere eigenen Monteure.') == 'Yes'
    rej('api_available', 'Yes', 'Im Kundenportal sehen Sie Ihre Daten.')
    assert ok('api_available', 'Yes', 'Über unsere API binden Sie Ihre Software an.') == 'Yes'
    rej('deumess_member', 'Yes', 'Wir sind zertifiziert.')
    assert ok('deumess_member', 'Yes', 'Mitglied im DEUMESS e.V.') == 'Yes'
    rej('aareon_integration', 'Yes', 'Schnittstellen zu Ihrer Verwaltungssoftware')


def test_text_items_in_quote():
    assert ok('device_manufacturers', 'Qundis', 'Wir verbauen Geräte von Qundis und Engelmann.') == 'Qundis'
    rej('device_manufacturers', 'Kamstrup', 'Wir verbauen Geräte von Qundis.')
    assert ok('radio_protocols', 'wM-Bus', 'Funk nach wM Bus Standard') == 'wM-Bus'
    assert ok('business_email', 'Info@X.de', 'E-Mail: info@x.de') == 'info@x.de'
    rej('business_email', 'info@x.de', 'E-Mail: kontakt@x.de')
    rej('business_email', 'datenschutz@x.de', 'E-Mail: datenschutz@x.de')
    rej('customer_segments', 'WEGs', 'Wir lesen Zähler ab.')
    rej('coverage_scope', 'Nationwide', 'Wir sind in Hessen aktiv.')
    assert ok('coverage_scope', 'Nationwide', 'bundesweit im Einsatz') == 'Nationwide'


# ---- code-read fields
def test_register_court_legal_form():
    assert checks.parse_register('Amtsgericht Bremen, HRB 19150 Umsatzsteuer')[0] == 'HRB 19150'
    assert checks.parse_register('Registernummer: HRA 4711 B')[0] == 'HRA 4711 B'
    assert checks.parse_register('kein Register') == (None, None)
    assert checks.parse_court('Registergericht: Amtsgericht Pinneberg')[0] == 'Amtsgericht Pinneberg'
    assert checks.parse_court('Amtsgericht Darmstadt HRB 99283')[0] == 'Amtsgericht Darmstadt'
    assert checks.legal_form('Muster GmbH & Co. KG') == 'GmbH & Co. KG'
    assert checks.legal_form('Muster Messdienst GmbH') == 'GmbH'
    assert checks.legal_form('Meier e.K.') == 'e.K.'
    assert checks.legal_form('Verein') is None


def test_address_phone_state():
    ad = checks.parse_address('HKA BREMEN GmbH Heizkostenabrechnungen Gravestrasse 9 28355 Bremen Telefon 0421')
    assert (ad['street'], ad['postcode'], ad['city']) == ('Gravestrasse 9', '28355', 'Bremen')
    ad = checks.parse_address('Muster GmbH, Kaiserstraße 14A, 25524 Itzehoe')
    assert (ad['street'], ad['postcode'], ad['city']) == ('Kaiserstraße 14A', '25524', 'Itzehoe')
    assert checks.parse_phone('Telefon: +49 (0) 4821 409 14 50')[0] == '+4948214091450'
    assert checks.parse_phone('Tel. 0049 (0) 421 2576104')[0] == '+494212576104'
    assert checks.parse_phone('Fax: 0421 123456 · Tel: 0421 999888')[0] == '+49421999888'
    assert checks.normalise_phone('06105/978620-0') == '+4961059786200'
    assert checks.pick_email('info@x.de datenschutz@x.de', 'x.de') == 'info@x.de'
    assert checks.pick_email('guess@other.de', 'x.de') is None
    if checks.GEO_PARQUET.exists():
        assert checks.plz_state('28355') == 'Bremen'
        assert checks.plz_state('25524') == 'Schleswig-Holstein'
    assert checks.plz_state('abc') is None
