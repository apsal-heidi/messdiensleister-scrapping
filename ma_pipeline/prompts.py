"""Field groups, field guides and Structured-Outputs schemas for extraction (PLAN 3.5).

Everything is generated from fields.json (type, allowed values, definition). Only PUBLIC fields
(stages Public core / Public optional) can appear. Short domain rules live in GUIDE_*; everything code can
verify (quote anchoring, numbers in quote, units, scope, enums, cues) is left to checks.py.
"""
from __future__ import annotations

import re

from . import fields as F

# ---------------------------------------------------------------- who fills what
# Fields set by other steps (never extracted here).
SET_ELSEWHERE = {'provider_category', 'primary_source_url', 'research_date', 'research_notes', 'website_url'}
# Fields read by code from Impressum / Kontakt text (checks.py), not asked of the model.
CODE_FIELDS = {'register_number', 'register_court', 'legal_form', 'hq_street', 'hq_postcode', 'hq_city',
               'federal_state', 'business_phone', 'impressum_url', 'registered_company_name',
               'membership_source_url', 'units_evidence_status'}
# Not fillable from page text (profile URLs sit in links, which the crawl does not keep; "active" must not be
# assumed from a working website).
NOT_EXTRACTED = {'company_linkedin_url', 'management_profile_url', 'active_company'}

# fields where several named items are expected: the model returns a list of {value, ref, quote, as_of}
MULTI = {'managing_director', 'shareholders', 'branch_locations', 'service_area', 'service_postcode_regions',
         'customer_segments', 'reference_customers', 'other_memberships', 'device_manufacturers',
         'gateway_manufacturers', 'radio_protocols', 'billing_software', 'other_software_partners',
         'data_export_formats'}
SEGMENTS = ('property managers', 'WEGs', 'housing companies', 'private landlords', 'commercial')
SCOPES = ('company', 'group', 'region')
NUMERIC_SCOPE = {'Integer', 'Currency', 'Number'}

GROUPS: dict[str, list[str]] = {
    'identity': ['company_name', 'founding_year', 'founding_date', 'managing_director', 'contact_person',
                 'contact_role', 'business_email', 'shareholders', 'parent_company', 'owner_managed',
                 'family_business', 'branch_locations', 'service_area', 'service_postcode_regions',
                 'coverage_scope'],
    'scale': ['managed_residential_units', 'units_as_of_year', 'managed_properties', 'managed_devices',
              'customers_count', 'employee_count', 'employee_count_year', 'customer_segments',
              'reference_customers', 'deumess_member', 'other_memberships'],
    'services': ['heating_cost_billing', 'operating_cost_billing', 'consumption_reading', 'device_rental',
                 'device_sales', 'installation_service', 'uvi', 'smoke_detector_service', 'legionella_testing',
                 'electricity_metering', 'commercial_metering', 'heat_pump_metering', 'white_label_services'],
    'hardware': ['device_manufacturers', 'gateway_manufacturers', 'own_hardware_brand', 'radio_protocols',
                 'oms_compatible', 'walk_drive_by', 'in_house_installation', 'external_installation_partners'],
    'software': ['billing_software', 'proprietary_software', 'customer_portal', 'tenant_portal', 'uvi_portal',
                 'mobile_app', 'api_available', 'arge_bved_exchange', 'aareon_integration', 'casavi_integration',
                 'impower_integration', 'other_software_partners', 'digital_order_processing', 'automated_billing',
                 'data_export_formats'],
    'financial': ['financial_reporting_year', 'annual_revenue_eur'],
}
GROUP_ORDER = tuple(GROUPS)


def check_groups() -> None:
    """Every extracted field is a public field; none is set elsewhere / by code. (Called by tests.)"""
    pub = {f['name'] for f in F.public_fields()}
    seen: set[str] = set()
    for g, names in GROUPS.items():
        for n in names:
            assert n in pub, f'{g}: {n} is not a public field'
            assert n not in SET_ELSEWHERE | CODE_FIELDS | NOT_EXTRACTED, f'{g}: {n} not for the model'
            assert n not in seen, f'{n} twice'
            seen.add(n)


def group_of(field: str) -> str | None:
    for g, names in GROUPS.items():
        if field in names:
            return g
    return None


def yesno_fields(group: str) -> list[str]:
    return [n for n in GROUPS[group] if F.field(n)['type'] == 'YesNo']


# ---------------------------------------------------------------- guides (one page per group)
COMMON = """You read German web pages of ONE metering-service company (Messdienstleister: heating/water metering,
meter reading, heating-cost billing) and return facts as JSON. Input lines look like "[pN:bM] text"; ref = "pN:bM" of
the block the fact comes from. quote = 3-30 words copied EXACTLY (same spelling) from that ONE block and containing the
value. No ellipses, no paraphrase. Only facts about THIS company, from its own words or from a page that clearly names it.
Not stated = null (or empty list). A wrong fact is worse than a missing one; never guess or infer.
as_of = year/date the page states for the fact (else null). Yes/No fields: value "Yes" needs a quote that shows the
company offers/has it; "No" only for an explicit negative statement; otherwise null. Numbers: plain integers, exactly as
printed, never added up; scope = company (this company's own total), group (whole corporate group), region (network total).
If a page covers several group companies, take only facts of the company named after "Firma:". Cookie banners, privacy notices and lists of third-party tools are not evidence."""

GUIDE = {
    'identity': """Group: identity, contact, ownership, geography. Impressum and Kontakt pages are the main source.
company_name = full legal name incl. legal form as in the Impressum (e.g. "Muster Messdienst GmbH").
founding_year / founding_date: only "gegründet/seit/Gründung" statements about the company itself (not predecessor firms).
managing_director: one item per Geschäftsführer/Inhaber/Vorstand as named in the Impressum (name only, no title).
contact_person: one named business contact (Ansprechpartner) with contact_role = job title; not the managing director
unless the page presents them as the contact.
business_email: a published professional address (info@, kontakt@ ...), never guessed; must be printed in the quote.
shareholders / parent_company: only documented owners/group ("Teil der X-Gruppe", "Gesellschafter"). owner_managed:
Yes only if the page says owner-/inhabergeführt or the founder runs it. family_business: Yes only if "Familienunternehmen".
service_area: cities/regions/Bundesländer the company serves as stated ("bundesweit", "im Raum Hannover"), one item each.
branch_locations: other offices/branches (Niederlassungen), as "City" or "City (PLZ)". service_postcode_regions: explicit PLZ
ranges/prefixes. coverage_scope: Nationwide ("bundesweit/deutschlandweit"), Multi-regional, Regional.""",
    'scale': """Group: scale, clients, memberships.
Units: Wohnungen/Wohneinheiten/Einheiten -> managed_residential_units; Geräte/Zähler/Messgeräte/Heizkostenverteiler ->
managed_devices; Liegenschaften/Objekte/Gebäude -> managed_properties; Kunden -> customers_count; Mitarbeiter ->
employee_count. Never use Stellplätze, Gewerbeeinheiten, Rauchwarnmelder or project examples. Only company-wide totals
("wir betreuen ...", "über 50.000 Wohnungen"), not single projects or group totals (use scope). *_year = year of that count.
customer_segments: use only: property managers, WEGs, housing companies, private landlords, commercial.
reference_customers: customers named as references (Referenzen), one item each. deumess_member: Yes only if the page says
Mitglied/Partner of DEUMESS (logo text counts). other_memberships: associations the company states to be member of
(VDIV, BVI, GdW, VdW, Haus & Grund, DGfM, ...), one item each, name as written.""",
    'services': """Group: services. Yes needs a statement that the company itself offers the service.
heating_cost_billing: Heiz- und Warmwasserkostenabrechnung. operating_cost_billing: Betriebs-/Nebenkostenabrechnung.
consumption_reading: Ablesung/Funkablesung/Verbrauchserfassung as a service. device_rental: Miete/Leasing of meters
(Zählermiete). device_sales: sale of metering hardware. installation_service: installation/Montage/Gerätetausch offered
(does NOT mean own staff). uvi: unterjährige Verbrauchsinformation offered. smoke_detector_service: Rauchwarnmelder
install/maintenance/inspection (a service only, not a meter). legionella_testing: Legionellen-/Trinkwasserprüfung.
electricity_metering: Stromzähler/Submetering Strom. commercial_metering: metering for Gewerbe/commercial properties.
heat_pump_metering: Wärmepumpen-Messkonzepte. white_label_services: services for other providers under their name.""",
    'hardware': """Group: hardware and operations.
device_manufacturers / gateway_manufacturers: one item per brand explicitly named as used/installed (Engelmann, QUNDIS,
Diehl, Kamstrup, ZENNER, Techem, ista, Brunata, Minol, Sontex, Itron, Apator ...); the brand must be printed in the quote.
Brands in a customer list or a partner list of a different kind are not device brands. radio_protocols: wM-Bus, OMS,
LoRaWAN, Zigbee, proprietary ... only if printed. oms_compatible: OMS explicitly mentioned. walk_drive_by: walk-by or
drive-by reading explicitly offered. own_hardware_brand: Yes only for own-branded hardware. in_house_installation: Yes
ONLY with an explicit statement of own technicians/Monteure/Montageteam ("unsere Monteure", "eigene Techniker"); plain
"Montage/Installation" is NOT enough. external_installation_partners: external/partner companies for installation named.""",
    'software': """Group: software and digital. A portal login proves a portal, not an API.
billing_software: named billing software/vendor, one item each. proprietary_software: Yes only if the page says own
developed software ("eigene Software", "selbst entwickelt"). customer_portal: online portal for landlords/property
managers (Kundenportal, Online-Service). tenant_portal: portal/app for tenants (Mieterportal, Mieter-App). uvi_portal:
digital access to UVI. mobile_app: branded app (App Store/Play Store). api_available: an API/interface explicitly stated
(API, REST, Webservice, Schnittstelle to software). arge_bved_exchange: ARGE HeiWaKo/BVED data exchange. aareon/casavi/
impower_integration: integration or partnership with that product named. other_software_partners: external software
products/partners named, one item each. digital_order_processing: online ordering/appointment workflow.
automated_billing: automated billing stated. data_export_formats: CSV, XML, Excel, DATEV, API ... one item each.""",
    'financial': """Group: financial. financial_reporting_year = fiscal year of the revenue figure.
annual_revenue_eur = annual revenue (Umsatz) of the company in EUR as plain integer (2,5 Mio. = 2500000), only if the quote
states revenue for that company. Never EBITDA, profit, balance sum or group revenue (use scope).""",
}


def instructions(group: str, names: list[str] | None = None) -> str:
    names = names or GROUPS[group]
    lines = [COMMON, '', GUIDE[group], '', 'FIELDS (definition from the data dictionary):']
    for n in names:
        f = F.field(n)
        allowed = [a for a in f['allowed'] if a != 'Unknown']
        extra = f' Allowed: {" / ".join(allowed)}.' if allowed and f['type'] in ('enum',) else ''
        lines.append(f'- {n}: {f["definition"]}{extra}')
    return '\n'.join(lines)


# ---------------------------------------------------------------- schema
def _value_schema(f: dict) -> dict:
    t = f['type']
    if t == 'YesNo':
        return {'type': 'string', 'enum': ['Yes', 'No']}
    if t == 'enum':
        return {'type': 'string', 'enum': [a for a in f['allowed'] if a != 'Unknown']}
    if t in ('Integer', 'Year', 'Currency'):
        return {'type': 'integer'}
    if t in ('Number', 'Percent'):
        return {'type': 'number'}
    if f['name'] == 'customer_segments':
        return {'type': 'string', 'enum': list(SEGMENTS)}
    return {'type': 'string'}


def _obj(props: dict) -> dict:
    return {'type': 'object', 'additionalProperties': False, 'properties': props, 'required': list(props)}


NSTR = {'type': ['string', 'null']}


def field_schema(name: str) -> dict:
    """Schema of one field: nullable evidence object, or a list of evidence objects for MULTI fields."""
    f = F.field(name)
    props = {'value': _value_schema(f), 'ref': {'type': 'string'}, 'quote': {'type': 'string'}, 'as_of': NSTR}
    if f['type'] in NUMERIC_SCOPE:
        props['scope'] = {'type': 'string', 'enum': list(SCOPES)}
    item = _obj(props)
    if name in MULTI:
        return {'type': 'array', 'items': item}
    return {'anyOf': [item, {'type': 'null'}]}


def schema(names: list[str]) -> dict:
    return _obj({n: field_schema(n) for n in names})


def text_format(names: list[str], group: str = 'facts') -> dict:
    """`text` parameter for responses.create (Structured Outputs, strict)."""
    return {'format': {'type': 'json_schema', 'name': f'ma_{group}', 'strict': True, 'schema': schema(names)}}


# ---------------------------------------------------------------- block routing keywords (matched on folded text)
def fold(s: str) -> str:
    s = (s or '').lower()
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss'), ('\u00ad', '')):
        s = s.replace(a, b)
    return s


ROUTE_KW = {
    'identity': r'gegruendet|gruendung|seit \d{4}|seit ueber|geschaeftsfuehr|inhaber|vorstand|gesellschaft|konzern|gruppe|'
                r'tochter|familie|niederlassung|standort|buero|bundesweit|deutschlandweit|regional|raum |region|'
                r'einzugsgebiet|einsatzgebiet|tel|e-?mail|@|ansprechpartner|vertreten|registergericht|hrb|hra|'
                r'unternehmen|firmengeschichte|historie',
    'scale': r'wohnung|wohneinheit|einheiten|zaehler|geraete|messgeraete|liegenschaft|objekte|gebaeude|kunden|'
             r'mitarbeiter|beschaeftigte|team von|referenz|verwalt|wohnungsunternehmen|genossenschaft|\bweg\b|'
             r'eigentuemer|mitglied|verband|deumess|vdiv|\bbvi\b|gdw|haus ?& ?grund|dgfm|partner|zertifi',
    'services': r'abrechnung|heizkosten|betriebskosten|nebenkosten|warmwasser|ablesung|ablesen|funk|fernab|verbrauch|'
                r'zaehlermiete|miete|leasing|verkauf|montage|installation|einbau|rauchwarn|rauchmelder|legionell|trinkwasser|'
                r'strom|gewerbe|waermepumpe|white|uvi|unterjaehrig|messdienst|leistung|service',
    'hardware': r'qundis|engelmann|diehl|kamstrup|zenner|techem|ista|brunata|minol|sontex|itron|apator|elster|'
                r'hersteller|geraete|zaehler|heizkostenverteiler|funk|wm-?bus|oms|lorawan|zigbee|gateway|walk-?by|drive-?by|'
                r'monteur|techniker|eigene|montage|installation|subunternehmer|partnerfirm|fachbetrieb|handwerk',
    'software': r'software|portal|app\b|api\b|schnittstelle|webservice|aareon|casavi|impower|domus|wodis|immoware|'
                r'hausverwaltungssoftware|abrechnungssoftware|bved|arge|heiwako|datenaustausch|export|csv|xml|datev|'
                r'online|digital|mieter|kundenportal|login|eigenentwicklung|selbst entwickelt|automatisch|automatisiert',
    'financial': r'umsatz|erloes|jahresabschluss|geschaeftsjahr|bilanz|revenue|mio',
}
# page kinds sent whole (up to the cap) per group; other pages only through keyword hits
FULL_KINDS = {
    'identity': ('impressum', 'kontakt', 'about'),
    'scale': ('about', 'referenzen', 'partner'),
    'services': ('services', 'portal', 'downloads'),
    'hardware': ('services', 'downloads', 'partner', 'pdf'),
    'software': ('portal', 'partner', 'services'),
    'financial': (),
}
KIND_PRIO = {'impressum': 0, 'kontakt': 1, 'about': 2, 'services': 3, 'portal': 4, 'referenzen': 5, 'partner': 6,
             'downloads': 7, 'pdf': 8, 'karriere': 9, 'home': 10}

_COOKIE = re.compile(r'cookie|consent|einwilligung|tracking|google analytics|matomo|datenschutzerkl|privacy policy|'
                     r'alle akzeptieren|einstellungen speichern', re.I)


def is_noise(text: str) -> bool:
    t = (text or '').strip()
    return len(t) < 3 or (bool(_COOKIE.search(t)) and len(t) < 400)
