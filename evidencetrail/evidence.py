"""Evidence store and the evidence gate.

Rule: no evidence, no claim. A claim survives only if every evidence ID it cites
was actually fetched during this investigation, and (when it quotes text) the
quoted text really appears in that evidence item.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field


@dataclass
class Item:
    id: str
    kind: str  # log | metric | trace | change
    ref: str   # human pointer: payment.log:1834, trace:abc..., payment.error_ratio
    text: str
    meta: dict


@dataclass
class EvidenceStore:
    items: dict[str, Item] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)  # sha256 of each item's text at add() time

    def add(self, kind: str, ref: str, text: str, meta: dict | None = None) -> str:
        h = hashlib.sha1(f"{kind}|{ref}|{text}".encode()).hexdigest()[:6]
        eid = f"{kind[0].upper()}-{h}"
        self.items[eid] = Item(eid, kind, ref, text, meta or {})
        self.hashes[eid] = hashlib.sha256(text.encode()).hexdigest()
        return eid

    def intact(self, eid: str) -> bool:
        """False if the item's text no longer matches the hash taken when it was fetched."""
        item = self.items.get(eid)
        return item is not None and self.hashes.get(eid) == hashlib.sha256(item.text.encode()).hexdigest()

    def get(self, eid: str) -> Item | None:
        return self.items.get(eid)


def _norm(s: str) -> str:
    s = s.lower().replace("\u201c", '"').replace("\u201d", '"').replace("\u2019", "'")
    s = re.sub(r"[^a-z0-9.%:_/ -]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_NUM = re.compile(r"^-?\d+(?:\.\d+)?%?$")


def _tokens(s: str) -> list[str]:
    """Words and numbers with JSON/punctuation noise (quotes, braces, colons, commas) removed.
    Numbers are canonicalised so 1950 == 1950.0; a number never matches a different number."""
    s = s.lower().replace("\u201c", '"').replace("\u201d", '"').replace("\u2019", "'")
    out = []
    for w in re.split(r"[^a-z0-9._%/-]+", s):
        w = w.strip(".-_/")
        if not w:
            continue
        if _NUM.match(w):
            pct = w.endswith("%")
            w = repr(float(w.rstrip("%"))) + ("%" if pct else "")
        out.append(w)
    return out


def quote_supported(quote: str, text: str) -> bool:
    """True if the quote appears in the evidence, ignoring punctuation, spacing and JSON
    formatting. A quote may skip fields between the ones it names (words in order, at least
    85% of them), but every number in it must appear in the evidence, in order, with the same value."""
    q, t = _tokens(quote), _tokens(text)
    if not q:
        return True
    n = len(q)
    if any(q == t[i:i + n] for i in range(len(t) - n + 1)):
        return True
    if n < 4:
        return False
    pos, hits = 0, 0
    for w in q:
        try:
            i = t.index(w, pos)
        except ValueError:
            if _NUM.match(w):
                return False  # a number that is not in the evidence is never tolerated
            continue
        hits, pos = hits + 1, i + 1
    return hits / n >= 0.85


@dataclass
class GateResult:
    kept: list[dict]
    dropped: list[dict]

    @property
    def precision(self) -> float:
        n = len(self.kept) + len(self.dropped)
        return len(self.kept) / n if n else 0.0


def gate(claims: list[dict], store: EvidenceStore) -> GateResult:
    kept, dropped = [], []
    for c in claims:
        ids = c.get("evidence_ids") or []
        problems = []
        if not ids:
            problems.append("no evidence cited")
        for eid in ids:
            item = store.get(eid)
            if item is None:
                problems.append(f"{eid} was never fetched (fabricated citation)")
            elif not store.intact(eid):
                problems.append(f"{eid}: evidence changed after it was fetched")
        quote = (c.get("quote") or "").strip()
        if quote and ids and not problems:
            if not any(quote_supported(quote, store.get(e).text) for e in ids):
                problems.append("quoted text not found in cited evidence")
        if problems:
            dropped.append({**c, "rejected_because": problems})
        else:
            kept.append({**c, "evidence": [vars(store.get(e)) for e in ids]})
    return GateResult(kept, dropped)
