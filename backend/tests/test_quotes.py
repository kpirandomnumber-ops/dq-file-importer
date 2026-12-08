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
    sn = client.post("/api/sniff", json={"upload_id": up["upload_id"], "options": opts}).json()
    r = client.post("/api/datasets", json={"upload_id": up["upload_id"], "options": opts}).json()
    wait(client, r["job"]["id"])
    q = client.post(f"/api/datasets/{r['dataset']['id']}/query", params={"issues": False}, json={}).json()
    return sn, client.get(f"/api/datasets/{r['dataset']['id']}").json(), q


def test_import_german_quotes_with_delimiter_inside(client):
    text = "id;name;ort\n1;„Müller; Hans“;„Köln“\n2;„Meier“;„Bonn; Beuel“\n3;Schulz;Berlin\n"
    sn, meta, q = _import(client, text)
    assert [e["key"] for e in sn["detected"]["enclosures"]] == ["„“"]
    assert sn["columns"] == ["id", "name", "ort"]
    assert sn["rows"][0] == ["1", "Müller; Hans", "Köln"]
    assert sn["detected"]["header"] is True
    assert meta["columns"] == ["id", "name", "ort"]
    assert meta["enclosures"] == ["„“"]
    assert [r["values"] for r in q["rows"]] == [
        ["1", "Müller; Hans", "Köln"], ["2", "Meier", "Bonn; Beuel"], ["3", "Schulz", "Berlin"]]


def test_import_windows1252_typographic_quotes(client):
    text = "id;text\r\n1;„Grüße; Welt“\r\n2;«Ça va»\r\n"
    sn, meta, q = _import(client, text, encoding="cp1252")
    assert {e["key"] for e in sn["detected"]["enclosures"]} == {"„“", "«»"}
    assert [r["values"][1] for r in q["rows"]] == ["Grüße; Welt", "Ça va"]


def test_import_japanese_and_french(client):
    text = "id,text\n1,「東京, 日本」\n2,«Paris, France»\n"
    _, _, q = _import(client, text)
    assert [r["values"][1] for r in q["rows"]] == ["東京, 日本", "Paris, France"]


def test_enclosures_can_be_disabled(client):
    text = "id;text\n1;„a“\n2;„b“\n"
    _, meta, q = _import(client, text, options={"enclosures": []})
    assert [r["values"][1] for r in q["rows"]] == ["„a“", "„b“"]


def test_single_quote_native(client):
    text = "id,text\n1,'a, b'\n2,'c'\n"
    sn, meta, q = _import(client, text)
    assert sn["enclosures"] == ["''"]
    assert [r["values"][1] for r in q["rows"]] == ["a, b", "c"]
