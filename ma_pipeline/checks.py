"""Code checks for extracted facts (PLAN 3.5) and the fields code reads itself.

Pure functions, no model and no DB. The model returns value + ref + quote; extract.py anchors the quote
(quotes.anchor) and then calls check_value() with the ANCHORED quote. Failures become 'rejected' facts with a reason.

Rules (Engineer Brief, lead-scraper lessons 2, 5, 6, 9):
  numbers / years / dates / e-mails / phones must be inside the quote | unit words decide the field (Wohnungen vs
  Geräte vs Liegenschaften vs Kunden) | only scope=company numbers fill | Yes needs a field cue in the quote, No needs
  an explicit negation | brand and name items must be printed in the quote | 'installation offered' is not
  in_house_installation | a portal is not an API | Rauchwarnmelder is a service, never a meter.
"""
from __future__ import annotations

import functools
import os
import re
from datetime import date
from pathlib import Path

from . import core, fields as F, quotes
from .prompts import MULTI, fold

OLD_NOTE = re.compile(r'\b(ca\.?|circa|rund|etwa|ueber|mehr als|mindestens|bis zu|knapp)\b')
_EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')


class Reject(ValueError):
    pass


# ---------------------------------------------------------------- unit classes (numbers)
_UNIT_CLASSES = [
    ('res', re.compile(r'^(wohnung|wohneinheit|wohn$|mietwohnung|eigentumswohnung|we$|whg|wohnraum)')),
    ('unit', re.compile(r'^(einheit|verwaltungseinheit|mieteinheit|nutzeinheit|nutzer$)')),
    ('com', re.compile(r'^(gewerbe|buero|laden|praxis|gewerbl|einzelhandel)')),
    ('park', re.compile(r'^(stellpl|garage|tiefgarage|parkpl|carport|duplex)')),
    ('bld', re.compile(r'^(objekt|haeuser|haus$|gebaeude|liegenschaft|immobilie|mehrfamilienh|zinsh|anlage)')),
    ('smoke', re.compile(r'^(rauchwarn|rauchmelder)')),
    ('dev', re.compile(r'^(geraet|zaehler|messgeraet|heizkostenverteiler|hkv|messstelle|funkzaehler|waermezaehler|'
                       r'wasserzaehler|messeinrichtung|ausstattung|erfassungsgeraet|waermemengenzaehler|messpunkt)')),
    ('cust', re.compile(r'^(kunde|kunden|auftraggeber|mandant|vertragspartner)')),
    ('emp', re.compile(r'^(mitarbeiter|beschaeftigte|angestellte|mitarbeitende|fachkraeft|kollege|kolleg|monteur|'
                       r'experten|spezialisten|koepfe|personen|menschen|teammitglied|servicetechniker|techniker)')),
]
FIELD_UNIT = {'managed_residential_units': {'res', 'unit'}, 'managed_properties': {'bld'},
              'managed_devices': {'dev'}, 'customers_count': {'cust'}, 'employee_count': {'emp'}}
_TOKEN = re.compile(r'[a-z0-9]+')


def _unit_class(tok: str) -> str | None:
    for name, rx in _UNIT_CLASSES:
        if rx.search(tok):
            return name
    return None


def unit_after(quote: str, end: int, start: int | None = None) -> tuple[str | None, str]:
    """Unit class of the words after the number ending at quote[end] (first 3 tokens), else of the 2 words before
    it. 'mixed' if residential and commercial words meet in the window."""
    after = _TOKEN.findall(fold(quote[end:end + 60]))[:5]
    classes = [c for c in (_unit_class(t) for t in after) if c]
    if classes and 'res' in classes[:3] and 'com' in classes[:3]:
        return 'mixed', 'residential and commercial words together'
    first3 = [c for c in (_unit_class(t) for t in after[:3]) if c]
    if first3:
        return first3[0], ''
    if start is not None:
        before = _TOKEN.findall(fold(quote[max(0, start - 40):start]))[-2:]
        cb = [c for c in (_unit_class(t) for t in before) if c]
        if cb:
            return cb[-1], 'unit word before the number'
    return None, ''


# ---------------------------------------------------------------- Yes / No cues (folded text)
NEG = r'(?:kein|keine|keinen|keiner|keinem|nicht|ohne|weder|nie|entfaellt)'
CUE = {
    'heating_cost_billing': r'heizkosten|waermekosten|warmwasser|energiekosten|verbrauchsabrechnung|abrechnung',
    'operating_cost_billing': r'betriebskosten|nebenkosten|hausgeld|abrechnung',
    'consumption_reading': r'ablesung|ablese|ablesen|auslesen|auslesung|verbrauchserfassung|erfassung|zaehlerstand|'
                           r'funkablesung|fernablesung|fernauslesung|meter reading|messdienst|messung|verbrauchs',
    'device_rental': r'miet|leasing|leihe|rental|zaehlermiete|geraetemiete',
    'device_sales': r'verkauf|kauf\b|kaufen|vertrieb|haendler|shop|bestell|lieferung|liefern',
    'installation_service': r'montage|installation|einbau|installier|monteur|tausch|ausstattung|inbetriebnahme|umruest|nachruest',
    'uvi': r'uvi|unterjaehrig|verbrauchsinformation',
    'smoke_detector_service': r'rauchwarn|rauchmelder',
    'legionella_testing': r'legionell|trinkwasseruntersuchung|trinkwasserpruef|trinkwasseranalyse|trinkwasserverordnung',
    'electricity_metering': r'strom|elektr|submetering',
    'commercial_metering': r'gewerbe|gewerblich|buero|industrie|unternehmen|geschaeftskunden|gewerbeimmobilien',
    'heat_pump_metering': r'waermepumpe',
    'white_label_services': r'white.?label|im namen|fuer andere|unterauftrag|subunternehmer|wiederverkauf|weiterverkauf|'
                            r'im auftrag (anderer|von messdienst|von abrechnungs)|partnermodell|private label',
    'own_hardware_brand': r'eigen\w* (marke|geraete|produkt|hardware|zaehler|funk)|own brand|eigenmarke|'
                          r'selbst (entwickelt|hergestellt)|hauseigen',
    'oms_compatible': r'\boms\b|open metering',
    'walk_drive_by': r'walk.?by|drive.?by|vorbeifahr|vorbeigeh|fahrzeug',
    'in_house_installation': r'(eigen\w*|unser\w*|firmeneigen\w*|hauseigen\w*|festangestellt\w*|angestellt\w*)\W+(?:\w+\W+){0,3}?'
                             r'(monteur|techniker|installateur|montageteam|servicetechniker|handwerker|'
                             r'mitarbeiter|fachkraefte|montagemitarbeiter|service-?team|technikteam|team)|'
                             r'(monteur|techniker|montageteam)\w*\W+(?:\w+\W+){0,3}?(unseres hauses|unseres unternehmens|'
                             r'des unternehmens|fest angestellt|festangestellt)|werkskundendienst|inhouse|in-house',
    'external_installation_partners': r'partner|subunternehmer|fremdfirm|kooperation|externe|fachbetrieb|dienstleister|'
                                      r'handwerksbetrieb|installationspartner|montagepartner',
    'proprietary_software': r'eigen\w* (software|entwicklung|loesung|plattform|programm)|selbst entwickelt|'
                            r'eigenentwicklung|inhouse|in-house|hauseigen\w* (software|system)|selbst programmiert',
    'customer_portal': r'portal|kundenlogin|login|online.?(service|zugang|zugriff)|web.?(zugang|portal)|webportal|kundenbereich',
    'tenant_portal': r'(mieter|nutzer|bewohner|endkunde)',
    'uvi_portal': r'uvi|unterjaehrig|verbrauchsinformation|verbrauchsdaten',
    'mobile_app': r'\bapp\b|\bapps\b|android|\bios\b|play store|app store|iphone|google play',
    'api_available': r'\bapi\b|rest.?api|webservice|web service|schnittstelle|\bsoap\b|interface',
    'arge_bved_exchange': r'bved|arge|heiwako|datenaustausch|dta',
    'aareon_integration': r'aareon|wodis',
    'casavi_integration': r'casavi',
    'impower_integration': r'impower',
    'digital_order_processing': r'(online|digital|portal|app|web)\W+(?:\w+\W+){0,6}?(auftrag|bestell|beauftrag|termin|buchung|ablesetermin)|'
                                r'(auftrag|bestell|beauftrag|termin|buchung)\w*\W+(?:\w+\W+){0,6}?(online|digital|portal|app|web)',
    'automated_billing': r'automat|vollautomatisch|automatisiert',
    'deumess_member': r'deumess',
    'owner_managed': r'inhaber|eigentuemergefuehrt|owner|gruender|gegruendet von|geschaeftsfuehrender gesellschafter|inhabergefuehrt',
    'family_business': r'famili|family|generation',
}
CUE2 = {   # a second cue that must ALSO appear
    'deumess_member': r'mitglied|member|partner|netzwerk|verband|angeschlossen|zertifiziert|gehoert|logo|e\.?v\.?',
    'tenant_portal': r'portal|app\b|online|login|webseite|internet|zugang|plattform|bereich',
    'uvi_portal': r'portal|online|app\b|digital|web|login|zugang|plattform',
}


def yesno_cue_ok(field: str, value: str, quote: str) -> str | None:
    """None if fine, else the reason. Cue regexes are matched on folded text."""
    q = re.sub(r'\bnicht (nur|mehr nur|allein|ausschliesslich)\b', 'auch', fold(quote))
    cue = CUE.get(field)
    if cue and not re.search(cue, q):
        return f'quote has no cue for {field}'
    c2 = CUE2.get(field)
    if c2 and not re.search(c2, q):
        return f'quote lacks second cue for {field}'
    if value == 'No':
        if not re.search(rf'\b{NEG}\b', q):
            return 'No without explicit negative statement'
    elif cue and (re.search(rf'\b{NEG}\b\W+(?:\w+\W+){{0,4}}?(?:{cue})', q)
                  or re.search(rf'(?:{cue})\w*\W+(?:\w+\W+){{0,4}}?\b{NEG}\b', q)):
        return 'quote negates the service (Yes rejected)'
    if field == 'api_available' and value == 'Yes' and not re.search(r'\bapi\b|webservice|web service|schnittstelle|soap|rest', q):
        return 'portal is not an API'
    return None


# ---------------------------------------------------------------- generic text items
def _toks(s: str) -> list[str]:
    return [t for t in _TOKEN.findall(fold(s)) if len(t) >= 2 or t.isdigit()]


def item_in_quote(item: str, quote: str) -> bool:
    """Brand / name / place appears in the quote: folded substring, or every token present (word order free)."""
    fi, fq = fold(item).strip(), fold(quote)
    if not fi:
        return False
    if fi in fq:
        return True
    squash = lambda s: re.sub(r'[^a-z0-9]', '', s)     # noqa: E731  wM-Bus == wm bus
    if len(squash(fi)) >= 3 and squash(fi) in squash(fq):
        return True
    it, qt = _toks(item), set(_toks(quote))
    return bool(it) and all(t in qt for t in it)


# ---------------------------------------------------------------- the main check
def check_value(field: str, value, quote: str, *, scope: str | None = None, as_of: str | None = None,
                page_date: str | None = None) -> tuple[object, str | None]:
    """Validate one model value against its ANCHORED quote. Returns (normalised value, note) or raises Reject.
    note is a review hint stored in facts.reason of a found fact (e.g. 'approximate')."""
    f = F.field(field)
    t = f['type']
    q = quotes.nz(quote)
    note = None
    try:
        if t == 'YesNo':
            v = F.v_enum(value, f['allowed'])
            if v == 'Unknown':
                raise Reject('Unknown is not a fact')
            r = yesno_cue_ok(field, v, q)
            if r:
                raise Reject(r)
            return v, None
        if t == 'enum':
            v = F.v_enum(value, f['allowed'])
            if v == 'Unknown':
                raise Reject('Unknown is not a fact')
            r = enum_cue_ok(field, v, q)
            if r:
                raise Reject(r)
            return v, None
        if t in ('Integer', 'Currency'):
            if not scope:
                raise Reject('scope missing')
            if scope != 'company':
                raise Reject(f'scope {scope}: only company totals fill')
            n = F.validate(field, value)
            hit = [(s, e) for v_, s, e in quotes.numbers_in(q) if v_ == n]
            if not hit:
                raise Reject(f'number {n} not in quote')
            if t == 'Integer' and field in FIELD_UNIT:
                cls, un = unit_after(q, hit[0][1], hit[0][0])
                if cls is None:
                    raise Reject('no unit word next to the number')
                if cls == 'mixed':
                    raise Reject(un)
                if cls not in FIELD_UNIT[field]:
                    raise Reject(f'unit "{cls}" does not fit {field}')
                if cls == 'unit':
                    note = 'generic "Einheiten": check they are residential'
                elif un:
                    note = un
            if field == 'annual_revenue_eur' and not re.search(r'umsatz|erloes|revenue', fold(q)):
                raise Reject('no Umsatz word in quote')
            if OLD_NOTE.search(fold(q)):
                note = (note + '; ' if note else '') + 'approximate / lower bound in quote'
            return n, note
        if t == 'Year':
            y = F.validate(field, value)
            has_year = re.search(rf'\b{y}\b', q) is not None
            if not has_year and not (field != 'founding_year' and str(y) == (page_date or '')[:4]):
                raise Reject(f'year {y} not in quote')
            if field == 'founding_year':
                if y > date.today().year:
                    raise Reject('founding year in the future')
                if not re.search(r'gegruendet|gruendung|seit|founded|since|besteht|im jahr|ins leben|entstand|'
                                 r'historie|geschichte|gruender', fold(q)):
                    raise Reject('no founding cue (gegründet/seit/Gründung) in quote')
            return y, None
        if t == 'Date':
            d = F.validate(field, value)
            if str(d) not in quotes.dates_in(q):
                raise Reject(f'date {d} not in quote')
            return d, None
        # ---- text / URL
        if field == 'business_email':
            v = F.v_text(value).strip().lower()
            if not quotes.email_in_quote(v, q):
                raise Reject('email not in quote')
            if BAD_LOCAL.search(v.split('@')[0]):
                raise Reject('not a business contact address')
            return v, None
        v = F.validate(field, value)
        if field == 'customer_segments':
            r = segment_cue_ok(str(v), q)
            if r:
                raise Reject(r)
            return v, None
        if field in MULTI or field in ('company_name', 'parent_company', 'contact_person', 'contact_role'):
            if not item_in_quote(str(v), q):
                raise Reject(f'"{v}" is not in the quote')
        return v, None
    except F.Invalid as e:
        raise Reject(f'invalid: {e}') from None


def enum_cue_ok(field: str, value: str, q: str) -> str | None:
    fq = fold(q)
    if field == 'coverage_scope':
        if value == 'Nationwide' and not re.search(r'bundesweit|deutschlandweit|ganz deutschland|bundesgebiet|'
                                                   r'deutschland ?weit|bundesrepublik', fq):
            return 'no nationwide cue in quote'
        if value == 'Multi-regional' and not re.search(r'ueberregional|mehrere|bundeslaender|norddeutschland|'
                                                       r'sueddeutschland|ostdeutschland|westdeutschland|mitteldeutschland|'
                                                       r'region', fq):
            return 'no multi-regional cue in quote'
        if value == 'Regional' and not re.search(r'region|raum|umgebung|rund um|stadt|kreis|land|nord|sued|ost|west', fq):
            return 'no regional cue in quote'
    return None


SEG_CUE = {'property managers': r'verwalt', 'WEGs': r'\bweg\b|eigentuemer|wohnungseigentum',
           'housing companies': r'wohnungsunternehmen|wohnungsgenossenschaft|wohnungsbau|genossenschaft|wohnungswirtschaft|'
                                r'wohnungsgesellschaft',
           'private landlords': r'privat|vermieter|eigentuemer', 'commercial': r'gewerbe|gewerblich|unternehmen|industrie'}


def segment_cue_ok(value: str, q: str) -> str | None:
    cue = SEG_CUE.get(value)
    if cue is None:
        return f'unknown segment {value!r}'
    return None if re.search(cue, fold(q)) else f'quote has no cue for segment {value}'


# ================================================================== code-read fields (Impressum / Kontakt)
LEGAL_FORMS = [
    (r'gmbh\s*&\s*co\.?\s*kgaa', 'GmbH & Co. KGaA'), (r'gmbh\s*&\s*co\.?\s*kg', 'GmbH & Co. KG'),
    (r'gmbh\s*&\s*co\.?\s*ohg', 'GmbH & Co. OHG'),
    (r'ug\s*\(haftungsbeschr\w*\)\s*&\s*co\.?\s*kg', 'UG (haftungsbeschränkt) & Co. KG'),
    (r'ag\s*&\s*co\.?\s*kg', 'AG & Co. KG'), (r'ug\s*\(haftungsbeschr\w*\)', 'UG (haftungsbeschränkt)'),
    (r'\bggmbh\b', 'gGmbH'), (r'\bgmbh\b|\bmbh\b', 'GmbH'), (r'\bkgaa\b', 'KGaA'), (r'\bse\b', 'SE'), (r'\bag\b', 'AG'),
    (r'\bkg\b', 'KG'), (r'\bohg\b', 'OHG'), (r'\be\.\s?k\.|\bek\b|\be\.\s?kfm\.|\be\.\s?kffr\.', 'e.K.'),
    (r'\be\.\s?g\.|\beg\b', 'eG'), (r'\be\.\s?v\.', 'e.V.'), (r'\bgbr\b', 'GbR'), (r'\bug\b', 'UG'),
    (r'\binh\.|\binhaber', 'Einzelunternehmen'),
]


def legal_form(name: str | None) -> str | None:
    n = (name or '').lower()
    for rx, label in LEGAL_FORMS:
        if re.search(rx, n):
            return label
    return None


REG_RE = re.compile(r'\b(HR\s?[AB]|GnR|VR|PR)\s*[:.\-]?\s*(\d{1,7})(?:\s*([A-Z])(?![A-Za-zÄÖÜäöüß]))?')
_COURT_NAME = (r"[A-ZÄÖÜ][A-Za-zÄÖÜäöüß.\-/]*(?:\s+(?!HR[AB]\b|Handelsregister|Registernummer|Steuer|USt|Umsatz|Gesch)"
               r"[A-ZÄÖÜ][A-Za-zÄÖÜäöüß.\-/]*){0,2}")
COURT_RE = re.compile(rf'(?:Amtsgericht|AG)\s+({_COURT_NAME})|Registergericht\s*[:\-]?\s*(?:Amtsgericht\s+)?({_COURT_NAME})')


def parse_register(text: str) -> tuple[str | None, str | None]:
    """(register_number 'HRB 12345', matched span) from Impressum text. Prefix kept (HRA/HRB/GnR/VR)."""
    m = REG_RE.search(text or '')
    if not m:
        return None, None
    prefix = re.sub(r'\s', '', m.group(1))
    num = f'{prefix} {m.group(2)}' + (f' {m.group(3)}' if m.group(3) else '')
    return num, m.group(0)


def parse_court(text: str) -> tuple[str | None, str | None]:
    m = COURT_RE.search(text or '')
    if not m:
        return None, None
    name = (m.group(1) or m.group(2) or '').strip().rstrip('.,;')
    return (f'Amtsgericht {name}' if name else None), m.group(0).strip()


_STOP_CITY = (r'(?:Tel|Telefon|Fax|Telefax|E-?Mail|Email|Mail|Mobil|Deutschland|Germany|Web|Internet|Gesch\w+|Amtsgericht|'
              r'Registergericht|Vertreten|USt|Steuer|Handelsregister|Inhaber|Telefonnummer|Kontakt|Impressum|Verantwortlich|'
              r'Ansprechpartner|Umsatzsteuer|Sitz)\b')
ADDR_RE = re.compile(
    r'(?P<street>[A-ZÄÖÜ][^\d\n,;·|]{2,45}?\s\d{1,4}\s?[A-Za-z]?(?:\s?[-–/]\s?\d{1,4}\s?[A-Za-z]?)?)\s*[,;·|\n]?\s*'
    r'(?:D[-\s])?(?P<plz>\d{5})\s+(?P<city>[A-ZÄÖÜ][A-Za-zÄÖÜäöüß.\-/]*'
    rf'(?:[ \-](?!{_STOP_CITY})[A-ZÄÖÜ][A-Za-zÄÖÜäöüß.\-/]*){{0,3}})')
_LEGAL_TAIL = re.compile(r'(?:GmbH|mbH|KG|AG|UG|OHG|GbR|e\.\s?V\.|eG|e\.\s?K\.|Co\.|SE)[\s,]+')
_STREET_LABEL = re.compile(r'^(?:Anschrift|Adresse|Sitz|Standort|Hauptsitz|Postanschrift|Besucheradresse|Firmensitz)\s*:?\s*', re.I)


_STREET_SUFFIX = re.compile(r'(str\.?|stra(ß|ss)e|weg|platz|allee|gasse|ring|damm|ufer|chaussee|hof|markt|steig|stieg|pfad|park|'
                            r'brücke|kamp|zeile|promenade|wall|tor|berg|feld)$', re.I)
_STREET_PREFIX = {'am', 'an', 'auf', 'im', 'in', 'zur', 'zum', 'alte', 'neue', 'untere', 'obere', 'große', 'kleine', 'bad',
                  'st.', 'dr.', 'prof.', 'der', 'dem', 'den', 'vor', 'hinter', 'unter', 'über'}


def _trim_street(street: str) -> str:
    """Keep only the street part: words before it (company claims, 'Heizkostenabrechnungen') are dropped."""
    toks = street.split()
    idx = [i for i, t in enumerate(toks[:-1]) if _STREET_SUFFIX.search(t.rstrip(','))]
    if not idx:
        return ' '.join(toks[-3:]) if len(toks) > 3 else street
    i = idx[-1]
    while i > 0 and toks[i - 1].lower() in _STREET_PREFIX:
        i -= 1
    return ' '.join(toks[i:])


def parse_address(text: str) -> dict | None:
    """{'street','postcode','city','span'} of the first German address in text. Street is trimmed after the
    last legal-form word and leading labels (None if it has no house number)."""
    for m in ADDR_RE.finditer(text or ''):
        street = m.group('street').strip()
        cut = None
        for lm in _LEGAL_TAIL.finditer(street):
            cut = lm.end()
        if cut:
            street = street[cut:]
        street = _STREET_LABEL.sub('', street).strip(' ,;|·')
        street = _trim_street(street)
        if not re.search(r'\d', street) or len(street) < 4:
            street = None
        return {'street': street, 'postcode': m.group('plz'), 'city': m.group('city').strip(' .,-'), 'span': m.group(0)}
    return None


PHONE_LABEL_RE = re.compile(
    r'(?<![A-Za-z])(?:Tel(?:efon)?|Fon|Phone|Zentrale|Telefonnummer|Rufnummer)\b\.?\s*(?:\([^)]{0,20}\))?\s*[:.]?\s*'
    r'(?P<num>(?:\+\s?49|0049|\(0\)|0)[\d\s/().\-]{5,}\d)', re.I)


def normalise_phone(raw: str | None) -> str | None:
    """'0421 123456' / '+49 (0) 421 12 34' / '0049 421 ...' -> '+49421123456' (text, no spaces)."""
    s = re.sub(r'\(0\)', '', raw or '')
    d = re.sub(r'\D', '', s)
    if s.strip().startswith('+'):
        d = d[2:] if d.startswith('49') else d
    elif d.startswith('0049'):
        d = d[4:]
    elif d.startswith('0'):
        d = d[1:]
    elif d.startswith('49') and len(d) > 10:
        d = d[2:]
    return '+49' + d if 6 <= len(d) <= 13 else None


def parse_phone(text: str) -> tuple[str | None, str | None]:
    """(+49 phone, matched span) from the first labelled, non-fax phone in text."""
    for m in PHONE_LABEL_RE.finditer(text or ''):
        if 'fax' in (text or '')[max(0, m.start() - 6):m.start()].lower():
            continue
        p = normalise_phone(m.group('num'))
        if p:
            return p, m.group(0)
    return None, None


def emails_in(text: str) -> list[str]:
    return [e.rstrip('.') for e in _EMAIL.findall(text or '')]


ROLE_LOCAL = ('info', 'kontakt', 'mail', 'office', 'service', 'zentrale', 'post', 'vertrieb', 'buero', 'hallo', 'anfrage', 'team')
BAD_LOCAL = re.compile(r'datenschutz|privacy|noreply|no-reply|abuse|webmaster|dsb|bewerbung|karriere|jobs|presse')


def pick_email(text: str, own_domain: str = '') -> str | None:
    """Published address from Impressum/Kontakt text: own-domain role address > other own-domain address > None."""
    cands = [e.lower() for e in emails_in(text) if not BAD_LOCAL.search(e.lower().split('@')[0])]
    own = [e for e in cands if own_domain and e.split('@')[1].removeprefix('www.').endswith(own_domain)]
    for e in own:
        if e.split('@')[0] in ROLE_LOCAL:
            return e
    return own[0] if own else None


IMPRESSUM_CONTENT = re.compile(r'impressum|angaben gemaess|verantwortlich|registergericht|handelsregister|umsatzsteuer|'
                               r'ust-?id|geschaeftsfuehr|vertretungsberechtigt|anbieterkennzeichnung|§ ?5')


def impressum_hit(blocks: list[dict]) -> dict | None:
    """First block of an impressum-kind page that proves it is a legal notice (content check)."""
    for b in blocks:
        if IMPRESSUM_CONTENT.search(fold(b['text'])):
            return b
    return None


# ---------------------------------------------------------------- federal state from the postcode
AGS_STATE = {'01': 'Schleswig-Holstein', '02': 'Hamburg', '03': 'Lower Saxony', '04': 'Bremen',
             '05': 'North Rhine-Westphalia', '06': 'Hesse', '07': 'Rhineland-Palatinate', '08': 'Baden-Württemberg',
             '09': 'Bavaria', '10': 'Saarland', '11': 'Berlin', '12': 'Brandenburg', '13': 'Mecklenburg-Vorpommern',
             '14': 'Saxony', '15': 'Saxony-Anhalt', '16': 'Thuringia'}
GEO_PARQUET = Path(os.environ.get('MA_GEO_PARQUET', core.ROOT.parent / 'lead-scraper' / 'data' / 'geo' / 'postcode_ags.parquet'))


@functools.lru_cache(maxsize=1)
def _plz_table() -> dict[str, str]:
    """postcode -> state name from the lead-scraper parquet (state of the most frequent municipality per postcode)."""
    if not GEO_PARQUET.exists():
        return {}
    import duckdb
    con = duckdb.connect()
    best: dict[str, tuple[int, str]] = {}
    for plz, ags, n in con.execute(f"SELECT postcode, ags, n FROM read_parquet('{GEO_PARQUET}')").fetchall():
        st = AGS_STATE.get((ags or '')[:2])
        if plz and st and (plz not in best or (n or 0) > best[plz][0]):
            best[plz] = (n or 0, st)
    con.close()
    return {k: v[1] for k, v in best.items()}


def plz_state(plz: str | None) -> str | None:
    """Federal state (English names of the Data Dictionary) of a German postcode, or None. Uses
    ma_pipeline.geo.plz_to_state if the M1 module provides it, else the local parquet fallback."""
    plz = (plz or '').strip()
    if not re.fullmatch(r'\d{5}', plz):
        return None
    try:
        from . import geo
        fn = getattr(geo, 'plz_to_state', None)
        if fn:
            st = fn(plz)
            if st in F.STATES:
                return st
    except Exception:  # noqa: BLE001 - geo module missing or other API: use the local table
        pass
    st = _plz_table().get(plz)
    return st if st in F.STATES else None
