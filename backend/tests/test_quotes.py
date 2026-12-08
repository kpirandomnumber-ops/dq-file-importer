import pytest

from app.quotes import PAIRS_BY_KEY, detect, needs_normalization, normalize_lines, resolve
from test_api import wait


@pytest.mark.parametrize("key", list(PAIRS_BY_KEY))
def test_detects_every_pair(key):
    p = PAIRS_BY_KEY[key]
    lines = ["a;b", f"1;{p.open}x; y{p.close}", f"2;{p.open}z{p.close}"]
    found = detect(lines, ";")
    assert found and found[0]["key"] == key
    assert found[0]["fields"] == 2


def test_normalize_mixed_pairs():
    lines = ['id;name;text', '1;„Müller; Hans“;„Er sagte "hi"“', '2;«x;y»;plain "q"', '3;"std; x";ok']
    out = list(normalize_lines(lines, resolve(["„“", "«»", '""']), ";"))
    assert out[1] == '1;"Müller; Hans";"Er sagte ""hi"""'
    assert out[2] == '2;"x;y";"plain ""q"""'
    assert out[3] == '3;"std; x";ok'
    assert needs_normalization(resolve(["„“"]))
    assert not needs_normalization(resolve(['""']))


def _import(client, text, encoding="utf-8", options=None):
    up = client.put("/api/uploads", params={"filename": "q.csv"}, content=text.encode(encoding)).json()
    opts = {"encoding": "latin-1" if encoding == "cp1252" else "utf-8", **(options or {})}
    sr = client.post("/api/sniff", json={"upload_id": up["upload_id"], "options": opts})
    assert sr.status_code == 200, (sr.status_code, sr.text)
    sn = sr.json()
    rr = client.post("/api/datasets", json={"upload_id": up["upload_id"], "options": opts})
    assert rr.status_code == 202, (rr.status_code, rr.text)
    r = rr.json()
    wait(client, r["job"]["id"])
    qr = client.post(f"/api/datasets/{r['dataset']['id']}/query", params={"issues": False}, json={})
    assert qr.status_code == 200, qr.text
    q = qr.json()
    return sn, client.get(f"/api/datasets/{r['dataset']['id']}").json(), q


def test_import_german_quotes_with_delimiter_inside(client):
    text = "id;name;ort\n1;„Müller; Hans“;„Köln“\n2;„Meier“;„Bonn; Beuel“\n3;Schulz;Berlin\n"
    sn, meta, q = _import(client, text)
    assert sn["detected"]["enclosure"] == "„“"
    assert sn["columns"] == ["id", "name", "ort"]
    assert sn["rows"][0] == ["1", "Müller; Hans", "Köln"]
    assert sn["detected"]["header"] is True
    assert meta["columns"] == ["id", "name", "ort"]
    assert meta["dialect"] == {"delimiter": ";", "enclosure": "„“", "header": True}
    assert [r["values"] for r in q["rows"]] == [
        ["1", "Müller; Hans", "Köln"], ["2", "Meier", "Bonn; Beuel"], ["3", "Schulz", "Berlin"]]


def test_import_windows1252_typographic_quotes(client):
    text = "id;text\r\n1;„Grüße; Welt“\r\n2;„Ça va“\r\n"
    sn, meta, q = _import(client, text, encoding="cp1252")
    assert sn["detected"]["enclosure"] == "„“"
    assert [r["values"][1] for r in q["rows"]] == ["Grüße; Welt", "Ça va"]


def test_latin1_without_quotes_is_transcoded(client):
    text = "id;text\n1;Grüße\n2;Straße\n"
    _, _, q = _import(client, text, encoding="cp1252")
    assert [r["values"][1] for r in q["rows"]] == ["Grüße", "Straße"]


@pytest.mark.parametrize("pair", ["「」", "«»", "“”", "»«", "‚‘", "＂＂"])
def test_import_other_languages(client, pair):
    o, c = pair[0], pair[1]
    text = f"id,text\n1,{o}Tokyo, Japan{c}\n2,{o}Paris, France{c}\n3,plain\n"
    sn, _, q = _import(client, text)
    assert sn["detected"]["enclosure"] == pair
    assert [r["values"][1] for r in q["rows"]] == ["Tokyo, Japan", "Paris, France", "plain"]


def test_enclosures_can_be_disabled(client):
    text = "id;text\n1;„a“\n2;„b“\n"
    _, meta, q = _import(client, text, options={"enclosure": ""})
    assert [r["values"][1] for r in q["rows"]] == ["„a“", "„b“"]


def test_single_quote_native(client):
    text = "id,text\n1,'a, b'\n2,'c'\n"
    sn, meta, q = _import(client, text)
    assert sn["detected"]["enclosure"] == "''"
    assert [r["values"][1] for r in q["rows"]] == ["a, b", "c"]


# Anonymisierte Nachbildung eines Bank-Exports: UTF-8 mit BOM, Komma als Trennzeichen,
# Beträge mit Dezimalkomma in Anführungszeichen, Kommas im Verwendungszweck, leere
# Felder und eine fehlende letzte Spalte.
BANK = (
    "\ufeffTyp,Datum,Karte,Betrag,Empfänger,IBAN,Zweck,Konto,Kategorie,Bar\n"
    'Lastschrift,28.10.2026,,"-4,79 €",Shop A,DE00123,"Bestellung 1, Ihr Einkauf, danke",111,Ausgaben\n'
    'Überweisung,27.10.2026,,"-250,00 €",Person B,DE00456,,111,Ausgaben\n'
    'Sparen,27.10.2026,,"-0,90 €",Tagesgeld,,"Aufrundung vom 26.10.2026 / -4,10 EUR",111,Sparen\n'
    'Gutschrift,26.10.2026,,"1.234,56 €",Firma C,DE00789,"Gehalt, Oktober",111,Einnahmen,\n'
)


def test_comma_file_with_quoted_commas(client):
    sn, meta, q = _import(client, BANK)
    assert sn["detected"]["delimiter"] == ","
    assert sn["detected"]["enclosure"] == '""'
    assert sn["detected"]["header"] is True
    assert meta["columns"][0] == "Typ" and len(meta["columns"]) == 10
    rows = [r["values"] for r in q["rows"]]
    assert [r[3] for r in rows] == ["-4,79 €", "-250,00 €", "-0,90 €", "1.234,56 €"]
    assert rows[0][6] == "Bestellung 1, Ihr Einkauf, danke"
    assert rows[2][6] == "Aufrundung vom 26.10.2026 / -4,10 EUR"
    assert all(len(r) == 10 for r in rows)


@pytest.mark.parametrize("delim", [",", ";", "\t", "|"])
@pytest.mark.parametrize("pair", ['""', "„“"])
def test_delimiter_inside_quotes_for_all_delimiters(client, delim, pair):
    o, c = pair[0], pair[1]
    others = "".join(x for x in [",", ";", "|"] if x != delim)
    text = (f"a{delim}b{delim}c\n"
            f"1{delim}{o}x{delim} y{others}{c}{delim}{o}z{c}\n"
            f"2{delim}{o}{delim}{delim}{c}{delim}w\n"
            f"3{delim}plain{delim}{o}q{delim}r{c}\n")
    sn, meta, q = _import(client, text)
    assert sn["detected"]["delimiter"] == delim
    assert sn["detected"]["enclosure"] == pair
    assert [r["values"][1:] for r in q["rows"]] == [
        [f"x{delim} y{others}", "z"], [f"{delim}{delim}", "w"], ["plain", f"q{delim}r"]]


def test_manual_options_always_return_preview(client):
    up = client.put("/api/uploads", params={"filename": "b.csv"}, content=BANK.encode()).json()
    for opts in [{"delimiter": ";"}, {"enclosure": ""}, {"enclosure": "„“"}, {"encoding": "latin-1"},
                 {"encoding": "utf-16"}, {"header": False}, {"delimiter": "|", "enclosure": "''"}]:
        r = client.post("/api/sniff", json={"upload_id": up["upload_id"], "options": opts})
        assert r.status_code == 200, (opts, r.text)
        sn = r.json()
        if "delimiter" in opts:
            assert sn["detected"]["delimiter"] == opts["delimiter"]
        if "enclosure" in opts:
            assert sn["detected"]["enclosure"] == opts["enclosure"]
    # Header aus -> Kopfzeile wird zur Datenzeile
    sn = client.post("/api/sniff", json={"upload_id": up["upload_id"], "options": {"header": False}}).json()
    assert sn["rows"][0][0] == "Typ"
