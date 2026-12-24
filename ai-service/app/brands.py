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

from .taxonomy import ALCOHOLIC_CATEGORIES, NON_ALCOHOLIC_MAX_ABV

_DATA = Path(__file__).with_name("data") / "brands_ro.json"
OCR_MAX_CHARS = 600
# A "brand" made only of these words is a description the model copied ("SUC NATURAL", "Ceai Negru").
GENERIC_WORDS = frozenset("""
suc sucuri natural nectar bautura racoritoare ceai negru verde lapte smantana frisca iaurt sana chefir bio eco apa
minerala plata carbogazoasa bere blonda bruna vin rosu alb roze sec demisec dulce sirop original premium classic
fresh juice water tea milk cream beer wine syrup the de cu si la
""".split())
# A joined OCR window starting with one of these is a phrase ("imbuteliat la Dorna"), never a multi-word brand.
LEADING_STOPWORDS = frozenset("la de cu din in pe si the of by and a al".split())
# "Jack Daniel's & Coca-Cola": a co-branded ready-to-drink; the list brand is only half of the name.
_CO_BRANDED = re.compile(r"[&+]|\b(?:and|x|si|și)\b", re.IGNORECASE)


@dataclass(frozen=True)
class BrandMatch:
    name: str
    categories: tuple[str, ...]
    exact: bool
    whole: bool = False  # exact, and the alias is the whole text (not a part of a longer string)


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
    best: tuple[int, int, dict, bool] | None = None  # (edits, -alias length, entry, whole): lower is better
    for alias, n_words, entry in _aliases():
        if ocr and entry.get("commonWord"):
            continue
        limit = _max_edits(len(alias), ocr)
        for size in {max(1, n_words - 1), n_words, n_words + 1}:
            for i in range(len(words) - size + 1):
                if ocr and size > 1 and words[i] in LEADING_STOPWORDS:
                    continue
                edits = _levenshtein("".join(words[i:i + size]), alias, limit)
                if edits <= limit and (best is None or (edits, -len(alias)) < best[:2]):
                    best = (edits, -len(alias), entry, size == len(words))
    if best is None:
        return None
    entry = best[2]
    return BrandMatch(name=entry["name"], categories=tuple(entry["categories"]), exact=best[0] == 0,
                      whole=best[0] == 0 and best[3])


def _may_change_category(old: str, new: str, abv: float | None, model_brand: bool) -> bool:
    if old == "water":  # water first: only a tonic/soda the model read as water (exact brand) may leave it
        return model_brand and new == "soda_mixer"
    if new in ALCOHOLIC_CATEGORIES:  # into alcohol only on the model's own whole brand, never from OCR text
        return model_brand
    # Alcohol policy: never relabel an alcoholic item (by category or printed ABV) as non-alcoholic.
    return old not in ALCOHOLIC_CATEGORIES and (abv is None or abv <= NON_ALCOHOLIC_MAX_ABV)


def resolve(brand: str | None, product: str | None, ocr_lines: list[str],
            category: str, abv: float | None = None) -> tuple[str | None, str]:
    """Returns (brand, category) after the brand list.

    The model's brand is matched first; only when it is missing or generic are the product and OCR text searched
    (strictly). A category outside the brand's known categories is replaced only on a strong match: the model's
    whole brand equal to a list name, or an exact name in the OCR text; a fuzzy or partial match only fixes the
    name. A water result, an alcoholic category and an ABV above 0.5 are never moved to a non-alcoholic category,
    and OCR text never moves a scan into an alcoholic one. A match whose categories do not include the final
    category is ignored (brand and category stay as the model read them).
    """
    from_model = bool(brand) and not is_generic(brand)
    if from_model:
        match = match_brand(brand)
        if match is not None and not match.whole and _CO_BRANDED.search(brand):
            return brand, category  # co-branded RTD: keep the model's brand
        strong = match is not None and match.whole
    else:
        match = match_brand(" ".join(filter(None, [product, *ocr_lines])), ocr=True)
        strong = match is not None and match.exact
    if match is None:
        return brand, category
    new = match.categories[0]
    if strong and category not in match.categories and _may_change_category(category, new, abv, from_model):
        category = new
    if category not in match.categories:  # the match does not fit the scan (another product): ignore it
        return brand, category
    return match.name, category
