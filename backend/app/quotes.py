"""Erkennung und Normalisierung feldumschließender Anführungszeichen.

DuckDB akzeptiert als Quote-Zeichen nur ein einzelnes ASCII-Zeichen. Dateien mit
typografischen Anführungszeichen („…“, «…», 「…」 usw.) werden deshalb vor dem
Import in eine Datei mit Standard-Quotes (") umgeschrieben. Dabei werden nur
Anführungszeichen an Feldgrenzen ersetzt; Trennzeichen innerhalb solcher Felder
bleiben Teil des Werts, enthaltene " werden verdoppelt.
"""
from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable


@dataclass(frozen=True)
class QuotePair:
    open: str
    close: str
    label: str

    @property
    def key(self) -> str:
        return self.open + self.close

    @property
    def native(self) -> bool:
        """Direkt von DuckDB verarbeitbar (gleiches ASCII-Zeichen auf beiden Seiten)."""
        return self.open == self.close and self.open.isascii()


QUOTE_PAIRS: list[QuotePair] = [
    QuotePair('"', '"', 'Gerade doppelte "…"'),
    QuotePair("'", "'", "Gerade einfache '…'"),
    QuotePair("`", "`", "Backtick `…`"),
    QuotePair("„", "“", "Deutsch „…“"),
    QuotePair("„", "”", "Polnisch/Ungarisch „…”"),
    QuotePair("‚", "‘", "Deutsch einfach ‚…‘"),
    QuotePair("‚", "’", "Einfach tief ‚…’"),
    QuotePair("“", "”", "Englisch “…”"),
    QuotePair("‘", "’", "Englisch einfach ‘…’"),
    QuotePair("”", "”", "Schwedisch/Finnisch ”…”"),
    QuotePair("’", "’", "Schwedisch einfach ’…’"),
    QuotePair("«", "»", "Französisch/Russisch «…»"),
    QuotePair("»", "«", "Deutsch/Dänisch »…«"),
    QuotePair("»", "»", "Schwedisch »…»"),
    QuotePair("‹", "›", "Französisch einfach ‹…›"),
    QuotePair("›", "‹", "Deutsch einfach ›…‹"),
    QuotePair("「", "」", "Japanisch/Chinesisch 「…」"),
    QuotePair("『", "』", "Japanisch/Chinesisch 『…』"),
    QuotePair("〝", "〞", "Ostasiatisch 〝…〞"),
    QuotePair("〝", "〟", "Ostasiatisch 〝…〟"),
    QuotePair("＂", "＂", "Vollbreite ＂…＂"),
    QuotePair("＇", "＇", "Vollbreite ＇…＇"),
    QuotePair("﹁", "﹂", "Vertikal ﹁…﹂"),
]
PAIRS_BY_KEY = {p.key: p for p in QUOTE_PAIRS}

# Python-Codec je Encoding-Option. Für "latin-1" wird Windows-1252 verwendet, weil dort
# die typografischen Anführungszeichen („ “ ” ‚ ‘ ’ « ») liegen.
PY_ENCODINGS = {"utf-8": "utf-8-sig", "utf8": "utf-8-sig", "latin-1": "cp1252", "utf-16": "utf-16"}


def py_encoding(encoding: str) -> str:
    return PY_ENCODINGS.get(encoding.lower(), encoding)


def read_sample(path: Path, encoding: str, max_bytes: int = 1 << 20, max_lines: int = 5000) -> list[str]:
    with path.open("rb") as fh:
        raw = fh.read(max_bytes)
    text = raw.decode(py_encoding(encoding), errors="replace")
    lines = text.splitlines()
    if len(raw) == max_bytes and lines:
        lines = lines[:-1]  # letzte Zeile ist evtl. abgeschnitten
    return lines[:max_lines]


def _line_regex(pairs: list[QuotePair], delimiter: str) -> re.Pattern[str]:
    """Erkennt ein vollständig umschlossenes Feld für jedes der Paare.

    Feldanfang (Zeilenanfang oder nach Trennzeichen, optionale Leerzeichen), Öffner,
    Inhalt (nicht gierig), Schließer, danach Leerzeichen und Trennzeichen oder Zeilenende.
    Gruppe i+1 enthält den Inhalt für pairs[i].
    """
    d = re.escape(delimiter) if delimiter else r"(?!)"
    alts = "|".join(rf"{re.escape(p.open)}(.*?){re.escape(p.close)}" for p in pairs)
    return re.compile(rf"(?:(?<=^)|(?<={d}))[ \t]*(?:{alts})[ \t]*(?={d}|$)", re.MULTILINE)


def detect(lines: list[str], delimiter: str | None) -> list[dict]:
    """Zählt Felder, die vollständig von einem Anführungszeichen-Paar umschlossen sind.

    Trennzeichen innerhalb umschlossener Felder werden berücksichtigt. Gibt alle
    gefundenen Paare sortiert nach Häufigkeit zurück.
    """
    delimiter = delimiter or ""
    text_chars = set("".join(lines))
    total = sum(len(ln.split(delimiter)) if delimiter else 1 for ln in lines) or 1
    out = []
    for p in QUOTE_PAIRS:
        if p.open not in text_chars or p.close not in text_chars:
            continue
        rx = _line_regex([p], delimiter)
        n = sum(len(rx.findall(ln)) for ln in lines if p.open in ln)
        if n:
            out.append({"key": p.key, "open": p.open, "close": p.close, "label": p.label,
                        "fields": n, "share": n / total})
    return sorted(out, key=lambda d: d["fields"], reverse=True)


def resolve(keys: list[str]) -> list[QuotePair]:
    pairs = []
    for k in keys:
        if k not in PAIRS_BY_KEY:
            raise ValueError(f"Unbekanntes Anführungszeichen-Paar: {k}")
        pairs.append(PAIRS_BY_KEY[k])
    return pairs


def needs_normalization(pairs: list[QuotePair]) -> bool:
    """True, wenn DuckDB die Paare nicht direkt verarbeiten kann."""
    return len(pairs) > 1 or any(not p.native for p in pairs)


def _replacer(pairs: list[QuotePair]) -> Callable[[re.Match[str]], str]:
    def repl(m: re.Match[str]) -> str:
        for i, p in enumerate(pairs):
            inner = m.group(i + 1)
            if inner is not None:
                if p.open == '"' and p.close == '"':
                    return '"' + inner + '"'  # bereits im Standardformat
                return '"' + inner.replace('"', '""') + '"'
        return m.group(0)  # pragma: no cover

    return repl


def normalize_text(text: str, pairs: list[QuotePair], delimiter: str) -> str:
    """Schneller Pfad für ganze Blöcke ohne gerade Anführungszeichen (")."""
    if '"' in text:
        return "\n".join(normalize_lines(text.split("\n"), pairs, delimiter))
    return _line_regex(pairs, delimiter).sub(_replacer(pairs), text)


def normalize_lines(lines: Iterable[str], pairs: list[QuotePair], delimiter: str) -> Iterable[str]:
    rx = _line_regex(pairs, delimiter)
    openers = {p.open for p in pairs}
    repl = _replacer(pairs)

    for line in lines:
        if not any(o in line for o in openers):
            yield _escape_plain(line, delimiter)
            continue
        out, pos = [], 0
        for m in rx.finditer(line):
            out.append(_escape_plain(line[pos:m.start()], delimiter))
            out.append(repl(m))
            pos = m.end()
        out.append(_escape_plain(line[pos:], delimiter))
        yield "".join(out)


def _escape_plain(segment: str, delimiter: str) -> str:
    """Nicht umschlossene Felder mit " müssen für den CSV-Leser gequotet werden."""
    if '"' not in segment:
        return segment
    parts = segment.split(delimiter) if delimiter else [segment]
    return delimiter.join(('"' + f.replace('"', '""') + '"') if '"' in f else f for f in parts)


def normalize_file(
    src: Path,
    dst: Path,
    pairs: list[QuotePair],
    delimiter: str,
    encoding: str,
    on_progress: Callable[[float], None] | None = None,
) -> None:
    """Schreibt src als UTF-8 nach dst (gestreamt).

    Bei nicht nativen Paaren werden die Anführungszeichen dabei vereinheitlicht.
    """
    size = max(1, src.stat().st_size)
    decoder = codecs.getincrementaldecoder(py_encoding(encoding))(errors="replace")
    done = 0
    buf = ""
    with src.open("rb") as fin, dst.open("w", encoding="utf-8", newline="\n") as fout:
        while True:
            chunk = fin.read(8 << 20)
            final = not chunk
            buf += decoder.decode(chunk, final=final)
            cut = len(buf) if final else buf.rfind("\n") + 1
            block, buf = buf[:cut], buf[cut:]
            if block:
                block = block.replace("\r\n", "\n")
                if not block.endswith("\n"):
                    block += "\n"
                if pairs and needs_normalization(pairs):
                    fout.write(normalize_text(block[:-1], pairs, delimiter))
                else:  # nur Umkodierung nach UTF-8
                    fout.write(block[:-1])
                fout.write("\n")
            done += len(chunk)
            if on_progress:
                on_progress(min(1.0, done / size))
            if final:
                break
