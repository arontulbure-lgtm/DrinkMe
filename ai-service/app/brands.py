"""Romanian/regional brand list + fuzzy brand matching, applied after the scan model (data/brands_ro.json).

The model often misreads Romanian names ("Timisoreono", "Pergenbier") or picks a category that does not fit a
well-known brand (Cappy as syrup, Nestea as juice). A brand is replaced only when it matches the list; nothing
is invented, and an unknown brand the model read is kept as is.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).with_name("data") / "brands_ro.json"
OCR_MAX_CHARS = 600
# A "brand" made only of these words is a description the model copied ("SUC NATURAL", "Ceai Negru").
GENERIC_WORDS = frozenset("""
suc sucuri natural nectar bautura racoritoare ceai negru verde lapte smantana frisca iaurt sana chefir bio eco apa
minerala plata carbogazoasa bere blonda bruna vin rosu alb roze sec demisec dulce sirop original premium classic
fresh juice water tea milk cream beer wine syrup the de cu si la
""".split())


@dataclass(frozen=True)
class BrandMatch:
    name: str
    categories: tuple[str, ...]
    exact: bool


def fold(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def is_generic(text: str | None) -> bool:
    return all(w in GENERIC_WORDS or w.isdigit() for w in fold(text).split())


@lru_cache(maxsize=1)
def _aliases() -> tuple[tuple[str, int, dict], ...]:
    """(alias without spaces, number of words, entry) for every name and alias."""
    out = []
    for entry in json.loads(_DATA.read_text(encoding="utf-8"))["brands"]:
        for alias in (entry["name"], *entry.get("aliases", [])):
            words = fold(alias).split()
            out.append(("".join(words), len(words), entry))
    return tuple(out)


def _max_edits(length: int, ocr: bool) -> int:
    if ocr:  # OCR text is noisy and long: stricter, so a random word does not become a brand
        return 0 if length <= 6 else 1
    return 0 if length <= 6 else 1 if length <= 9 else 2


def _levenshtein(a: str, b: str, limit: int) -> int:
    """Edit distance, or limit + 1 once it is certain to exceed limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def match_brand(text: str | None, *, ocr: bool = False) -> BrandMatch | None:
    """Best list brand found in text (diacritics, case, spacing ignored; a few misread letters allowed)."""
    words = fold(text[:OCR_MAX_CHARS] if text else "").split()
    best: tuple[int, int, dict] | None = None  # (edits, -alias length, entry): lower is better
    for alias, n_words, entry in _aliases():
        if ocr and entry.get("commonWord"):
            continue
        limit = _max_edits(len(alias), ocr)
        for size in {max(1, n_words - 1), n_words, n_words + 1}:
            for i in range(len(words) - size + 1):
                edits = _levenshtein("".join(words[i:i + size]), alias, limit)
                if edits <= limit and (best is None or (edits, -len(alias)) < best[:2]):
                    best = (edits, -len(alias), entry)
    if best is None:
        return None
    entry = best[2]
    return BrandMatch(name=entry["name"], categories=tuple(entry["categories"]), exact=best[0] == 0)


def resolve(brand: str | None, product: str | None, ocr_lines: list[str],
            category: str) -> tuple[str | None, str]:
    """Returns (brand, category) after the brand list.

    The model's brand is matched first; only when it is missing or generic are the product and OCR text searched
    (strictly). A category outside the brand's known categories is replaced only on a strong match: the model's
    own brand reading, or an exact name in the OCR text.
    """
    if brand and not is_generic(brand):
        match = match_brand(brand)
        strong = True
    else:
        match = match_brand(" ".join(filter(None, [product, *ocr_lines])), ocr=True)
        strong = match is not None and match.exact
    if match is None:
        return brand, category
    if strong and category not in match.categories:
        category = match.categories[0]
    return match.name, category
