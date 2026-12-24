"""Romanian/regional brand list + fuzzy matching after the model's answer (app/brands.py)."""
import pytest

from app import brands
from tests.conftest import make_settings
from app.pipeline import build_scan_result
from app.schemas import ScanTimings


def name_of(text):
    m = brands.match_brand(text)
    return m.name if m else None


@pytest.mark.parametrize("read, canonical", [
    ("Timisoreana", "Timișoreana"),
    ("TIMIȘOREANA", "Timișoreana"),
    ("Timisoreono", "Timișoreana"),      # two letters misread
    ("Pergenbier", "Bergenbier"),
    ("PELARULE HUSI", "Husi"),
    ("fusetea", "Fuzetea"),
    ("Fuze Tea", "Fuzetea"),
    ("Coca Cola", "Coca-Cola"),
    ("CocaCola", "Coca-Cola"),
    ("Golden Brau", "Golden Brau"),
    ("Ursus Cooler", "Ursus"),
    ("Lipton Ice Tea", "Lipton Ice Tea"),
    ("Murfatlar", "Murfatlar"),
    ("Cramele Recas", "Recaș"),
])
def test_known_brands_map_to_canonical(read, canonical):
    assert name_of(read) == canonical


@pytest.mark.parametrize("read", [
    "Happy",          # one letter from "Cappy": too short for a fuzzy match
    "Spritz",         # one letter from "Sprite"
    "Bombay Sapphire",
    "Heineken",
    "Stella Artois",
    "",
    None,
])
def test_no_brand_is_invented(read):
    assert name_of(read) is None


def test_generic_words_are_not_brands():
    assert brands.is_generic("SUC NATURAL")
    assert brands.is_generic("Ceai Negru")
    assert not brands.is_generic("Prigat")


def test_resolve_replaces_misread_brand_and_fixes_category():
    brand, category = brands.resolve("Timisoreono", "Timisoreono", [], "energy_drink")
    assert (brand, category) == ("Timișoreana", "beer")


def test_resolve_keeps_unknown_confident_brand_and_category():
    assert brands.resolve("Bombay Sapphire", "London Dry Gin", [], "spirit") == ("Bombay Sapphire", "spirit")


def test_resolve_keeps_compatible_category():
    # Jidvei makes still and sparkling wine: a sparkling Jidvei stays sparkling.
    assert brands.resolve("Jidvei", "Spumant", [], "sparkling_wine") == ("Jidvei", "sparkling_wine")


@pytest.mark.parametrize("brand, model_category, expected", [
    ("Cappy", "syrup", "juice"),
    ("Cappy", "soda_mixer", "juice"),
    ("Prigat", "syrup", "juice"),
    ("Santal", "soda_mixer", "juice"),
    ("Tymbark", "syrup", "juice"),
    ("Nestea", "juice", "soda_mixer"),     # iced tea → soda_mixer (ingredient-taxonomy rule 5)
    ("Fuzetea", "juice", "soda_mixer"),
    ("Lipton Ice Tea", "juice", "soda_mixer"),
    ("Schweppes", "water", "soda_mixer"),
    ("Napolact", "juice", "dairy_cream"),
])
def test_known_brand_category_overrides(brand, model_category, expected):
    assert brands.resolve(brand, None, [], model_category)[1] == expected


def test_ambiguous_brand_does_not_override_its_categories():
    # Dorna is both a water and a dairy brand.
    assert brands.resolve("Dorna", "Lapte", [], "dairy_cream")[1] == "dairy_cream"
    assert brands.resolve("Dorna", None, [], "water")[1] == "water"


def test_generic_brand_is_looked_up_in_product_and_ocr():
    assert brands.resolve("Ceai Negru", "Uzetea", [], "soda_mixer") == ("Fuzetea", "soda_mixer")
    assert brands.resolve("SUC NATURAL", "SUC NATURAL", ["PRIGAT", "portocale 1L"], "juice") == ("Prigat", "juice")
    assert brands.resolve(None, None, ["Bere blonda", "URSUS PREMIUM"], "beer") == ("Ursus", "beer")


def test_ocr_lookup_is_strict_and_skips_common_words():
    # "stejar" (oak) and "noroc" (cheers) are brands but also everyday words printed on labels.
    assert brands.resolve(None, None, ["maturat in baric de stejar", "Noroc!"], "wine") == (None, "wine")
    # A fuzzy OCR hit sets the brand but is not strong enough to change the model's category.
    assert brands.resolve(None, "Uzetea", [], "juice") == ("Fuzetea", "juice")


def test_ocr_lookup_never_overrides_a_real_model_brand():
    assert brands.resolve("Heineken", None, ["Ursus"], "beer") == ("Heineken", "beer")


# ── through build_scan_result ────────────────────────────────────────────────
RAW = {"readable": True, "isDrinkIngredient": True, "isPlainWater": False, "category": "energy_drink",
       "brand": "Timisoreono", "product": "Timisoreono", "style": "lager", "abv": 5, "volumeMl": 500,
       "confidence": 0.9}


def build(raw, ocr=()):
    return build_scan_result(raw, list(ocr), make_settings(), "vision:test", ScanTimings(ocrMs=0, visionMs=1, totalMs=1))


def test_pipeline_applies_brand_and_category_fix():
    res = build(RAW)
    assert res.status == "recognized"
    assert res.item.brand == "Timișoreana" and res.item.category == "beer"
    assert res.item.isAlcoholic is True and res.item.flags == []


def test_pipeline_schweppes_read_as_water_becomes_soda():
    res = build({**RAW, "category": "water", "isPlainWater": True, "brand": "Schweppes", "product": "Tonic", "abv": None})
    assert res.status == "recognized" and res.item.category == "soda_mixer"


def test_pipeline_water_brand_stays_water():
    res = build({**RAW, "category": "water", "isPlainWater": True, "brand": "Borsec", "product": None, "abv": None})
    assert res.status == "water" and res.item.brand == "Borsec"
