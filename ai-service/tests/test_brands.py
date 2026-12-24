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


def test_resolve_exact_brand_fixes_category():
    assert brands.resolve("TIMISOREANA", "Timisoreana", [], "energy_drink") == ("Timișoreana", "beer")


def test_resolve_fuzzy_brand_fixes_name_but_not_category():
    # A misread brand gets its canonical name when the category fits; only an exact whole-brand match may
    # change the category, and a match whose categories do not fit the final category is ignored.
    assert brands.resolve("Timisoreono", "Timisoreono", [], "beer") == ("Timișoreana", "beer")
    assert brands.resolve("Timisoreono", "Timisoreono", [], "energy_drink") == ("Timisoreono", "energy_drink")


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
    # A fuzzy OCR hit is not strong enough to change the model's category, and then it is ignored.
    assert brands.resolve(None, "Uzetea", [], "juice") == (None, "juice")


def test_ocr_lookup_never_overrides_a_real_model_brand():
    assert brands.resolve("Heineken", None, ["Ursus"], "beer") == ("Heineken", "beer")


# ── through build_scan_result ────────────────────────────────────────────────
RAW = {"readable": True, "isDrinkIngredient": True, "isPlainWater": False, "category": "energy_drink",
       "brand": "Timisoreono", "product": "Timisoreono", "style": "lager", "abv": 5, "volumeMl": 500,
       "confidence": 0.9}


def build(raw, ocr=()):
    return build_scan_result(raw, list(ocr), make_settings(), "vision:test", ScanTimings(ocrMs=0, visionMs=1, totalMs=1))


def test_pipeline_applies_brand_and_category_fix():
    res = build({**RAW, "brand": "Timisoreana"})
    assert res.status == "recognized"
    assert res.item.brand == "Timișoreana" and res.item.category == "beer"
    assert res.item.isAlcoholic is True and res.item.flags == []


def test_pipeline_schweppes_read_as_water_becomes_soda():
    res = build({**RAW, "category": "water", "isPlainWater": True, "brand": "Schweppes", "product": "Tonic", "abv": None})
    assert res.status == "recognized" and res.item.category == "soda_mixer"


def test_pipeline_water_brand_stays_water():
    res = build({**RAW, "category": "water", "isPlainWater": True, "brand": "Borsec", "product": None, "abv": None})
    assert res.status == "water" and res.item.brand == "Borsec"


# ── alcohol policy: never relabel an alcoholic item as non-alcoholic ─────────
@pytest.mark.parametrize("brand", ["Jack Daniel's & Coca-Cola", "Absolut & Sprite", "Captain Morgan & Pepsi"])
def test_co_branded_rtd_keeps_brand_and_alcoholic_category(brand):
    assert brands.resolve(brand, None, [], "spirit", abv=7) == (brand, "spirit")


@pytest.mark.parametrize("brand", ["Jack Daniel's & Coca-Cola", "Absolut & Sprite", "Captain Morgan & Pepsi"])
def test_pipeline_co_branded_rtd_stays_alcoholic(brand):
    res = build({**RAW, "category": "spirit", "brand": brand, "product": None, "abv": 7})
    assert res.item.category == "spirit" and res.item.brand == brand and res.item.isAlcoholic is True


def test_brand_inside_longer_string_never_changes_category():
    assert brands.resolve("Coca-Cola Zero Rum Edition", None, [], "spirit") == ("Coca-Cola Zero Rum Edition", "spirit")


def test_exact_soda_brand_never_moves_alcoholic_category():
    assert brands.resolve("Coca-Cola", None, [], "spirit") == ("Coca-Cola", "spirit")
    assert brands.resolve("Sprite", None, [], "beer") == ("Sprite", "beer")


def test_exact_soda_brand_never_moves_to_non_alcoholic_when_abv_above_limit():
    assert brands.resolve("Coca-Cola", None, [], "juice", abv=7)[1] == "juice"
    assert brands.resolve("Coca-Cola", None, [], "juice", abv=0.5)[1] == "soda_mixer"


def test_pipeline_ocr_abv_blocks_move_to_non_alcoholic():
    res = build({**RAW, "category": "juice", "brand": "Coca-Cola", "product": None, "abv": None}, ocr=["alc. 7% vol"])
    assert res.item.category == "juice"


def test_non_alcoholic_beer_stays_beer_and_non_alcoholic():
    assert brands.resolve("Ursus Cooler 0%", None, [], "beer", abv=0) == ("Ursus", "beer")
    res = build({**RAW, "category": "beer", "brand": "Ursus Cooler 0%", "product": "Cooler 0%", "abv": 0})
    assert res.item.brand == "Ursus" and res.item.category == "beer" and res.item.isAlcoholic is False
    # Read as a soda by the model: a brand inside a longer string does not change the category.
    assert brands.resolve("Ursus Cooler 0%", None, [], "soda_mixer", abv=0) == ("Ursus Cooler 0%", "soda_mixer")


# ── place names in OCR / fuzzy matches never override the scan ───────────────
def test_place_name_in_ocr_does_not_turn_water_into_beer():
    assert brands.resolve(None, None, ["Imbuteliat la Miercurea Ciuc"], "water") == (None, "water")
    assert brands.resolve(None, None, ["Imbuteliat la Miercurea Ciuc"], "juice") == (None, "juice")


def test_preposition_window_does_not_build_la_dorna():
    assert brands.resolve(None, None, ["imbuteliata la Dorna Candrenilor"], "water") == (None, "water")
    assert brands.resolve(None, None, ["imbuteliata la Dorna Candrenilor"], "juice") == (None, "juice")


@pytest.mark.parametrize("line", ["Imbuteliat la Borsec", "Izvor Zizin", "Bilbor, jud. Harghita",
                                  "Biborteni", "Stanceni", "Produs in Bucovina", "Podgoria Murfatlar",
                                  "Cotnari, Iasi", "Harghita"])
def test_ocr_place_names_never_change_category(line):
    assert brands.resolve(None, None, [line], "juice")[1] == "juice"


def test_water_result_category_is_never_overridden():
    assert brands.resolve("Ursus", None, [], "water")[1] == "water"
    assert brands.resolve(None, None, ["URSUS"], "water")[1] == "water"
    assert brands.resolve("Napolact", None, [], "water")[1] == "water"


def test_fuzzy_model_brand_never_changes_category():
    assert brands.resolve("Cascada", None, [], "juice") == ("Cascada", "juice")  # not renamed to a spirit brand
    res = build({**RAW, "category": "juice", "brand": "Cascada", "product": "Suc de mere", "abv": None})
    assert res.item.category == "juice" and res.item.isAlcoholic is False


def test_partial_match_with_unfitting_category_keeps_model_brand():
    assert brands.resolve("Jack Daniel's Coca-Cola", None, [], "spirit") == ("Jack Daniel's Coca-Cola", "spirit")


@pytest.mark.parametrize("line", ["FABRICAT IN NEUMARKT", "Imbuteliat la Jidvei", "Purcari", "Cricova",
                                  "Tohani", "Budureasca"])
def test_ocr_match_never_moves_non_alcoholic_scan_into_alcohol(line):
    assert brands.resolve(None, None, [line], "juice") == (None, "juice")


def test_ocr_exact_match_keeps_fitting_category():
    assert brands.resolve(None, None, ["NEUMARKT"], "beer") == ("Neumarkt", "beer")
    assert brands.resolve(None, None, ["SCHWEPPES tonic"], "juice") == ("Schweppes", "soda_mixer")


def test_scan_prompt_dairy_cream_matches_taxonomy():
    # ingredient-taxonomy: dairy_cream = milk, cream (incl. whipping cream) and plant milks only.
    from app.prompts import SCAN_SYSTEM
    dairy = SCAN_SYSTEM[SCAN_SYSTEM.index("- dairy_cream:"):SCAN_SYSTEM.index("A milk or cream carton")].lower()
    for word in ("milk", "whipping cream", "plant milks", "lapte", "frișcă"):
        assert word in dairy
    for word in ("sour cream", "yogurt", "iaurt", "kefir", "chefir", "sana", "lapte bătut"):
        assert word not in dairy
