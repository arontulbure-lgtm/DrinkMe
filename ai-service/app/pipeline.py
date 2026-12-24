"""Scan and recipe pipelines: model call → normalise → validate against the API schema."""
from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from typing import Any

from pydantic import ValidationError

from . import brands, imaging, prompts
from .config import Settings
from .ollama_client import ModelInvalidOutput, ModelTimeout, ModelUnavailable, OllamaClient
from .schemas import (
    ModelRecipe, ModelRecipes, ModelScan, Recipe, RecipeRequest, RecipeResponse, RecipeTimings, ScanItem, ScanRequest,
    ScanResult, ScanTimings,
)
from .taxonomy import CATEGORIES, DEFAULT_ABV, NON_ALCOHOLIC_MAX_ABV, flags_for, is_alcoholic

log = logging.getLogger("ai-service.pipeline")

_SCAN_SCHEMA = ModelScan.model_json_schema()
_RECIPES_SCHEMA = ModelRecipes.model_json_schema()
ETHANOL_G_PER_ML = 0.789
SCAN_TOTAL_BUDGET_S = 17.0
GRAMS_PER_STANDARD_DRINK = 10.0


def _clean(value: Any, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFC", value)
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    text = re.sub(r"\s+", " ", text).strip()
    if not text or text.lower() in {"null", "none", "unknown", "n/a"}:
        return None
    return text[:max_len]


def _num(value: Any, lo: float, hi: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if lo <= value <= hi else None


# ── Scan ─────────────────────────────────────────────────────────────────────
def _read_on_label(parsed: ModelScan, ocr_lines: list[str]) -> bool:
    """True when the brand or product the model gave is also in the OCR text (3+ letters, accents and case folded)."""
    label = _fold(" ".join(ocr_lines)).replace(" ", "")
    for value in (parsed.brand, parsed.product):
        word = _fold(_clean(value, 120) or "").replace(" ", "")
        if len(word) >= 3 and word in label:
            return True
    return False


# Milk and cream words (ingredient-taxonomy dairy_cream, en + ro + common pack languages), accents folded.
_DAIRY_WORDS = re.compile(r"(lapte|milk|milch|lait|latte|smantana|frisca|cream|sahne|creme|iaurt|yog|kefir|chefir|"
                          r"\bsana\b)")


VOLUME_MIN_ML, VOLUME_MAX_ML = 20, 3000
# A number with no unit after it (a price such as "10.5" or "105", a weight, a count); "0,5 | L" split over two OCR
# lines is not bare.
_BARE_NUMBER_RE = re.compile(r"(?<![\d.,])(\d{1,4}(?:[.,]\d{1,3})?)(?![\d.,])(?!\s*\|?\s*(?:ml|cl|l|ltr|litre|liter)\b)(?!\s*%)",
                             re.IGNORECASE)


def plausible_volume(model_ml: Any, ocr_lines: list[str]) -> float | None:
    """Volume in ml: a number with ml/cl/l in the OCR text wins; the model's number is kept only when it is in
    20-3000 ml and is not a unitless OCR number, as is or scaled (a shelf price "10.5" read as 1050 ml)."""
    ocr_ml = imaging.volume_from_text(ocr_lines)
    if ocr_ml is not None and VOLUME_MIN_ML <= ocr_ml <= VOLUME_MAX_ML:
        return ocr_ml
    value = _num(model_ml, VOLUME_MIN_ML, VOLUME_MAX_ML)
    if value is None:
        return None
    for m in _BARE_NUMBER_RE.finditer(" | ".join(ocr_lines)):
        bare = float(m.group(1).replace(",", "."))
        # Equal too: a bare "105" next to a model 105 ml is the price; with the unit OCR would have read it above.
        if bare > 0 and any(abs(value - bare * f) < 0.5 for f in (1, 10, 100, 1000)):
            return None
    return round(value)


# Fruits and flavours the model may invent in the style. A style that names one the label does not show is dropped.
_FLAVOURS: tuple[tuple[str, ...], ...] = (
    ("apple", "mar", "mere"), ("peach", "piersic"), ("orange", "portocal"), ("lemon", "lamai"), ("lime",),
    ("cherr", "cires", "visin"), ("strawberr", "capsun"), ("raspberr", "zmeur"), ("grape", "strugur"),
    ("pear", "pere", "para"), ("pineapple", "ananas"), ("mango",), ("banana",), ("cranberr", "merisor"),
    ("blueberr", "afin"), ("watermelon", "pepene"), ("apricot", "caise"), ("plum", "prune"), ("grapefruit",),
    ("pomegranate", "rodie"), ("passion", "fructul pasiunii"), ("coconut", "cocos"), ("mint", "menta"),
    ("ginger", "ghimbir"), ("vanilla", "vanili"), ("elderflower", "soc"), ("multifruct", "multifruit", "multivitamin"),
)
_NOT_A_FLAVOUR = re.compile(r"\b(?:lemonad|limonad)\w*")


def _flavour_hits(text: str) -> list[tuple[str, ...]]:
    words = _NOT_A_FLAVOUR.sub(" ", text)
    hits = []
    for group in _FLAVOURS:
        for stem in group:
            # Short stems ("mar", "lim", "soc") only as whole words; longer ones also as word starts ("piersici").
            pattern = rf"\b{re.escape(stem)}\b" if len(stem) <= 4 else rf"\b{re.escape(stem)}"
            if re.search(pattern, words):
                hits.append(group)
                break
    return hits


def label_style(style: Any, label_texts: list[str]) -> str | None:
    """The style shown to the user. A bare category code is not a style, and a fruit or flavour that is not on the
    label (OCR text, brand, product) is made up: then null rather than "apple juice" on a peach juice."""
    text = _clean(style, 80)
    if text is None or text.lower() in CATEGORIES:
        return None
    label = _fold(" ".join(label_texts))
    for group in _flavour_hits(_fold(text)):
        # OCR often drops a first letter ("ortocale"), so the stem without it also counts.
        if not any(stem in label or (len(stem) >= 5 and stem[1:] in label) for stem in group):
            return None
    return text


def build_scan_result(raw: dict[str, Any], ocr_lines: list[str], settings: Settings, model: str,
                      timings: ScanTimings) -> ScanResult:
    try:
        parsed = ModelScan.model_validate(raw)
    except ValidationError as exc:
        raise ModelInvalidOutput() from exc

    def result(status: str, item: ScanItem | None, suggest: bool) -> ScanResult:
        return ScanResult(status=status, item=item, suggestBarcode=suggest, model=model, timings=timings)

    confidence = max(0.0, min(1.0, parsed.confidence))
    # The 4B model often calls a sharp non-drink photo "unreadable". When the brand or product it read is also in the
    # OCR text, the label was readable: that is a non-drink, not a blurry photo (which gives no OCR text).
    if not parsed.readable and not parsed.isDrinkIngredient and not _read_on_label(parsed, ocr_lines):
        return result("unclear", None, True)
    category = parsed.category if parsed.category in CATEGORIES else None
    # The 4B model sometimes names dairy_cream for a milk carton and still says "not a drink ingredient". The prompt
    # defines milk and cream as drink ingredients, so a readable, confident dairy answer wins, but only when a dairy
    # word is on the label (an olive-oil bottle also came back as dairy_cream + not an ingredient).
    dairy = (category == "dairy_cream" and parsed.readable and confidence >= settings.scan_min_confidence
             and _DAIRY_WORDS.search(_fold(" ".join([*ocr_lines, parsed.brand or "", parsed.product or "",
                                                     parsed.style or ""]))) is not None)
    if not parsed.isDrinkIngredient and not dairy:
        return result("not_ingredient", None, False)
    if parsed.isPlainWater and category in (None, "water"):
        category = "water"
    if category is None:
        return result("unclear", None, True)
    abv = _num(parsed.abv, 0, 96)
    ocr_abv = imaging.abv_from_text(ocr_lines)
    if ocr_abv is not None and (abv is None or abs(abv - ocr_abv) > 1.5):
        abv = ocr_abv  # the printed number wins over the model's reading
    brand, category = brands.resolve(_clean(parsed.brand, 80), _clean(parsed.product, 120), ocr_lines, category, abv)
    volume = plausible_volume(parsed.volumeMl, ocr_lines)

    item = ScanItem(
        category=category,
        brand=brand,
        product=_clean(parsed.product, 120),
        style=label_style(parsed.style, [*ocr_lines, parsed.brand or "", parsed.product or ""]),
        abv=abv,
        volumeMl=volume,
        isAlcoholic=is_alcoholic(category, abv),
        flags=flags_for(category),
        confidence=round(confidence, 3),
    )
    if category == "water":
        return result("water", item, False)
    if not parsed.readable or confidence < settings.scan_min_confidence:
        return result("low_confidence", item, True)
    return result("recognized", item, False)


async def run_scan(req: ScanRequest, client: OllamaClient, settings: Settings) -> ScanResult:
    started = time.perf_counter()
    # Off the event loop: a large decode must not block health checks and other requests.
    img, model_b64 = await asyncio.to_thread(imaging.decode_image, req.imageBase64, req.mimeType, settings.max_image_side)
    ocr_lines: list[str] = []
    ocr_ms = 0
    if settings.ocr_enabled:
        t0 = time.perf_counter()
        try:
            ocr_lines = await asyncio.to_thread(imaging.run_ocr, img)
        except Exception as exc:  # noqa: BLE001 - OCR is a hint; the model still runs
            log.warning("ocr failed: %s", type(exc).__name__)
        ocr_ms = int((time.perf_counter() - t0) * 1000)
    del img
    t1 = time.perf_counter()
    raw = await client.chat_json(
        settings.vision_model, prompts.SCAN_SYSTEM, prompts.scan_user_message(ocr_lines, req.language), _SCAN_SCHEMA,
        images=[model_b64], temperature=0.1, num_predict=256,
    )
    vision_ms = int((time.perf_counter() - t1) * 1000)
    timings = ScanTimings(ocrMs=ocr_ms, visionMs=vision_ms, totalMs=int((time.perf_counter() - started) * 1000))
    result = build_scan_result(raw, ocr_lines, settings, settings.vision_model, timings)
    # The server gives the whole scan 20 s; the second pass gets what is left of SCAN_TOTAL_BUDGET_S (17 s), at most
    # its own budget, and is skipped when under 2 s remain.
    remaining = SCAN_TOTAL_BUDGET_S - (time.perf_counter() - started)
    if (settings.second_pass_model and result.status in ("low_confidence", "unclear")
            and min(settings.second_pass_budget_s, remaining) >= 2.0):
        result = await _second_pass(result, model_b64, ocr_lines, client, settings, started, req.language)
    return result


def _rank(result: ScanResult) -> tuple[int, float]:
    """Higher is better: a confident answer beats an unsure one; then confidence."""
    order = {"recognized": 3, "water": 3, "not_ingredient": 2, "low_confidence": 1, "unclear": 0}
    return order[result.status], result.item.confidence if result.item else 0.0


async def _second_pass(first: ScanResult, model_b64: str, ocr_lines: list[str], client: OllamaClient,
                       settings: Settings, started: float, language: str = "en") -> ScanResult:
    """Re-reads the label with the larger model; keeps whichever answer is better. A failure keeps the first."""
    t0 = time.perf_counter()
    try:
        # Bounded: on an 8 GB GPU the larger model may first have to be loaded (a swap of ~20 s). Past the budget the
        # first answer is returned, so the app offers the barcode instead of timing out.
        raw = await asyncio.wait_for(client.chat_json(
            settings.second_pass_model, prompts.SCAN_SYSTEM, prompts.scan_user_message(ocr_lines, language), _SCAN_SCHEMA,
            images=[model_b64], temperature=0.1, num_predict=256, keep_alive=settings.second_pass_keep_alive,
        ), timeout=min(settings.second_pass_budget_s, SCAN_TOTAL_BUDGET_S - (time.perf_counter() - started)))
        second_ms = int((time.perf_counter() - t0) * 1000)
        timings = first.timings.model_copy(update={"secondPassMs": second_ms, "totalMs": int((time.perf_counter() - started) * 1000)})
        second = build_scan_result(raw, ocr_lines, settings, f"{settings.vision_model}+{settings.second_pass_model}", timings)
    except (ModelInvalidOutput, ModelTimeout, ModelUnavailable, asyncio.TimeoutError) as exc:
        log.warning("second pass skipped: %s", type(exc).__name__)
        return first.model_copy(update={"timings": first.timings.model_copy(update={
            "secondPassMs": int((time.perf_counter() - t0) * 1000), "totalMs": int((time.perf_counter() - started) * 1000)})})
    if _rank(second) > _rank(first):
        return second
    return first.model_copy(update={"model": second.model, "timings": second.timings})


# ── Recipes ──────────────────────────────────────────────────────────────────
_ALCOHOL_HINTS = {
    "spirit": ("vodka", "gin", "rum", "whisky", "whiskey", "bourbon", "tequila", "mezcal", "brandy", "cognac",
               "tuica", "palinca", "rachiu", "votca", "vodca", "rom", "coniac", "pisco", "cachaca"),
    "liqueur": ("liqueur", "lichior", "amaretto", "triple sec", "cointreau", "kahlua", "baileys", "limoncello"),
    "vermouth_aperitif": ("vermouth", "vermut", "aperol", "campari", "aperitif"),
    "sparkling_wine": ("prosecco", "champagne", "cava", "spumant", "sampanie"),
    "wine": ("wine", "vin "),
    "beer": ("beer", "bere", "lager", "ipa", "stout"),
    "cider": ("cider", "cidru"),
    "bitters": ("bitters",),
}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def abv_floor(name: str) -> float:
    folded = f" {_fold(name)} "
    if any(w in folded for w in ("non-alcoholic", "alcohol-free", "fara alcool", "0.0", "zero")):
        return 0.0
    if "ginger beer" in folded or "root beer" in folded or "bere de ghimbir" in folded:
        return 0.0
    for category, words in _ALCOHOL_HINTS.items():
        if any(re.search(rf"(?<![a-z]){re.escape(w.strip())}(?![a-z])", folded) for w in words):
            return DEFAULT_ABV[category]
    return 0.0


def compute_strength(ingredients: list[dict[str, Any]]) -> tuple[float, float]:
    """Returns (estimatedAbv %, standardDrinks) from ml ingredients; ice and solids are ignored."""
    total_ml = 0.0
    ethanol_ml = 0.0
    for ing in ingredients:
        if ing["unit"] != "ml":
            continue
        total_ml += ing["amount"]
        ethanol_ml += ing["amount"] * ing["abv"] / 100
    if total_ml <= 0:
        return 0.0, 0.0
    return round(ethanol_ml / total_ml * 100, 1), round(ethanol_ml * ETHANOL_G_PER_ML / GRAMS_PER_STANDARD_DRINK, 2)


def normalise_recipe(raw: dict[str, Any], language: str) -> Recipe | None:
    ingredients = []
    for ing in raw.get("ingredients", [])[:12]:
        name = _clean(ing.get("name"), 80)
        amount = _num(ing.get("amount"), 0.01, 1000)
        unit = ing.get("unit")
        if not name or amount is None or unit not in ("ml", "g", "piece"):
            return None
        abv = _num(ing.get("abv"), 0, 100) or 0.0
        abv = max(abv, abv_floor(name))
        if abv <= NON_ALCOHOLIC_MAX_ABV:
            abv = 0.0  # taxonomy rule 1: up to 0.5 % counts as non-alcoholic (a juice the model gave 0.1 %, a 0.0 beer)
        ingredients.append({"name": name, "amount": round(amount, 1), "unit": unit, "abv": abv,
                            "optional": bool(ing.get("optional", False))})
    estimated_abv, standard_drinks = compute_strength(ingredients)
    steps = [s for s in (_clean(step, 300) for step in raw.get("steps", [])[:10]) if s]
    tags = [t for t in (_clean(tag, 30) for tag in raw.get("tags", [])[:6]) if t]
    try:
        return Recipe(
            name=_clean(raw.get("name"), 80) or "",
            description=_clean(raw.get("description"), 300) or "",
            ingredients=ingredients,
            steps=steps,
            glass=_clean(raw.get("glass"), 60) or "",
            garnish=_clean(raw.get("garnish"), 80),
            method=raw.get("method"),
            estimatedAbv=estimated_abv,
            standardDrinks=standard_drinks,
            isAlcoholic=any(ing["abv"] > NON_ALCOHOLIC_MAX_ABV for ing in ingredients),
            tags=tags,
            language=language,
        )
    except ValidationError:
        return None


async def run_recipes(req: RecipeRequest, client: OllamaClient, settings: Settings) -> RecipeResponse:
    started = time.perf_counter()
    names = [i.name for i in req.ingredients]
    system = prompts.recipe_system(req.language, req.mode, req.basics, req.mocktailsOnly, req.count)
    user = prompts.recipe_user_message(req.mode, names, req.excludeNames, req.count, req.basics, req.styleHint)
    raw = await client.chat_json(
        settings.text_model, system, user, _RECIPES_SCHEMA, temperature=0.7, num_predict=2600, num_ctx=6144,
    )
    try:
        raw_list = raw["recipes"]
        if not isinstance(raw_list, list):
            raise TypeError("recipes is not a list")
    except (KeyError, TypeError) as exc:
        raise ModelInvalidOutput() from exc
    recipes: list[Recipe] = []
    dropped = 0
    seen = {_fold(n) for n in req.excludeNames}
    # Each recipe is validated on its own: one malformed recipe must not cost the whole batch.
    for item in raw_list:
        try:
            model_recipe = ModelRecipe.model_validate(item)
        except ValidationError:
            dropped += 1
            continue
        recipe = normalise_recipe(model_recipe.model_dump(), req.language)
        if recipe is None or _fold(recipe.name) in seen or (req.mocktailsOnly and recipe.isAlcoholic):
            dropped += 1
            continue
        seen.add(_fold(recipe.name))
        recipes.append(recipe)
    return RecipeResponse(
        recipes=recipes[: req.count], dropped=dropped, model=settings.text_model,
        timings=RecipeTimings(totalMs=int((time.perf_counter() - started) * 1000)),
    )
