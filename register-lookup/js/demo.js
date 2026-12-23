// Invented companies for the demo mode. None of them exists.
const CITIES = [
  ["Lübeck", "23552", "Lübeck"], ["München", "80331", "München"], ["Berlin", "10115", "Berlin (Charlottenburg)"],
  ["Köln", "50667", "Köln"], ["Stuttgart", "70173", "Stuttgart"],
];
const NAMES = [
  "Fantasia Messdienst", "Zählerzauber Abrechnung", "Beispiel Wärmedienst", "Mustermann Messtechnik",
  "Luftschloss Heizkosten", "Nimmerland Verbrauchsservice", "Wolkenkuckuck Ablesedienst", "Phantasie Zählerservice",
  "Märchenwald Messdienst", "Utopia Abrechnungen", "Traumtal Wärmemessung", "Regenbogen Zähler",
  "Einhorn Messservice", "Drachenfels Wärmedienst", "Sternschnuppe Ablesung", "Zauberberg Messtechnik",
  "Nebelinsel Abrechnung", "Mondschein Zählerdienst", "Atlantis Wassermessung", "Schlaraffen Heizkosten",
  "Kuckucksheim Messdienst", "Pusteblume Verbrauchsdienst", "Fabelhaft Wärmemessung", "Irgendwo Zählerservice",
  "Nirgendsheim Abrechnungen",
];
const FORMS = [["GmbH", "HRB"], ["GmbH", "HRB"], ["GmbH & Co. KG", "HRA"], ["UG", "HRB"], ["e.K.", "HRA"]];

export function demoLeads() {
  return NAMES.map((name, i) => {
    const [city, postcode, court] = CITIES[i % CITIES.length];
    const [form, type] = FORMS[i % FORMS.length];
    const noNumber = i % 8 === 4;
    const noCourt = i % 11 === 5;
    return {
      id: `DEMO-${String(i + 1).padStart(2, "0")}`, also: [], name: `${name} ${form}`, street: `Musterweg ${i + 1}`,
      postcode, city, legal_form: form, register: noNumber ? null : { type, number: String(900001 + i), suffix: "" },
      court: noCourt ? null : court, open: type === "HRB" ? "DK" : "AD",
      hint: noNumber ? "No number known: search by name." : noCourt ? "Court unknown: search by name." : "",
      also_ad: type === "HRB" && i % 5 === 1 ? "managing director, address" : "", rank: i + 1,
    };
  });
}
