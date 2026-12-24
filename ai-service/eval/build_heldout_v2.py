"""Fresh blind held-out scan set: D:\\AI\\datasets\\heldout-ro-v2 (never in git).

Why: heldout-ro-v1 misses are known to the people tuning the Romanian brand list, so v1 is no longer fully blind.
v2 shares NO product with the excluded sets: no barcode, no Commons file, no normalised brand+product name and no
near-identical image (8x8 difference hash, Hamming distance <= 6) with any manifest passed to --exclude.

HELD OUT: never used to tune prompts, thresholds, brand lists or models. Only for reporting (docs/ai/EVAL_REPORT.md).

Sources (openly licensed only):
- Open Food Facts (CC BY-SA 3.0 images): drinks sold in Romania, by brand tag and by Romania category. The scan
  category comes from the OFF categories (same table as server/ai/openFoodFacts.js); the brand is the consumer
  brand printed on the label (CANON table), not the company or retailer listed by OFF.
- Open Products Facts / Open Beauty Facts / OFF non-drinks (CC BY-SA 3.0): negatives (medicines, cleaning,
  cosmetics, snacks, coffee beans).
- Wikimedia Commons (free licences only, never NC/ND/fair use; project contact in the User-Agent as its robot
  policy requires): real-world photos. Labels come from the search intent, so every Commons row starts with
  "review": true and is checked on a contact sheet by review_heldout_v2.py.
- Derived blurry copies (same licence, status "unclear").

Same manifest format as heldout-ro-v1, so `run_eval.py scan --dataset D:\\AI\\datasets\\heldout-ro-v2` works.

Usage (from ai-service/):
  python -I eval/build_heldout_v2.py fetch     # search APIs -> <out>/_cache/*.json (slow: OFF allows 10 searches/min)
  python -I eval/build_heldout_v2.py build     # select, download, exclude, write manifest.jsonl
  python -I eval/build_heldout_v2.py sheets    # contact sheets in <out>/_sheets/ for the blind label review
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFilter

DEFAULT_OUT = Path(r"D:\AI\datasets\heldout-ro-v2")
DEFAULT_EXCLUDE = [Path(r"D:\AI\datasets\heldout-ro-v1\manifest.jsonl"), Path(r"D:\AI\datasets\scan-v1\manifest.jsonl")]
UA = "DrinkMeEval/0.2 (open dataset builder; contact: drinkmesocialapp@gmail.com)"
OFF, OPF, OBF = "world.openfoodfacts.org", "world.openproductsfacts.org", "world.openbeautyfacts.org"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
FREE_LICENCES = ("cc0", "public domain", "pd", "cc by", "cc-by")
SEARCH_GAP_S = 6.5   # OFF: max 10 search requests per minute
IMAGE_GAP_S = 1.0    # <= 1 request per second everywhere else
FIELDS = "code,product_name,product_name_ro,brands,image_front_url,categories_tags,quantity"

# Same order and tags as server/ai/openFoodFacts.js TAG_MAP (most specific first).
TAG_MAP = [
    (["en:energy-drinks"], "energy_drink"),
    (["en:flavoured-waters", "en:flavored-waters"], "soda_mixer"),
    (["en:waters", "en:mineral-waters", "en:spring-waters", "en:natural-mineral-waters", "en:sparkling-waters"], "water"),
    (["en:tonic-water", "en:tonic-waters", "en:sodas", "en:colas", "en:carbonated-drinks", "en:lemonades", "en:iced-teas",
      "en:ginger-beers", "en:ginger-ales"], "soda_mixer"),
    (["en:syrups", "en:simple-syrups", "en:flavoured-syrups"], "syrup"),
    (["en:juices", "en:fruit-juices", "en:nectars", "en:vegetable-juices", "en:orange-juices"], "juice"),
    (["en:milks", "en:creams", "en:plant-based-milks", "en:dairy-drinks",
      # not in openFoodFacts.js: plant milks are dairy_cream in the taxonomy skill, label set accordingly
      "en:milk-substitutes", "en:plant-based-milk-alternatives"], "dairy_cream"),
    (["en:liqueurs", "en:cream-liqueurs"], "liqueur"),
    (["en:vermouths", "en:aperitifs", "en:bitters", "en:bitter-aperitifs"], "vermouth_aperitif"),
    (["en:sparkling-wines", "en:champagnes", "en:proseccos", "en:cavas"], "sparkling_wine"),
    (["en:wines", "en:red-wines", "en:white-wines", "en:rose-wines", "en:fortified-wines"], "wine"),
    (["en:ciders"], "cider"),
    (["en:beers", "en:lagers", "en:non-alcoholic-beers"], "beer"),
    (["en:spirits", "en:distilled-spirits", "en:distilled-beverages", "en:hard-liquors", "en:eaux-de-vie", "en:gins",
      "en:vodkas", "en:rums", "en:whiskies", "en:brandies", "en:tequilas", "en:fruit-brandies"], "spirit"),
]
# Products tagged with these are not clean drink positives (yogurt, cheese, vinegar, sweets...): skipped, not labelled.
SKIP_TAGS = {"en:yogurts", "en:fermented-milk-products", "en:kefirs", "en:cheeses", "en:butters", "en:desserts",
             "en:vinegars", "en:sauces", "en:candies", "en:chocolates", "en:ice-creams", "en:coffees", "en:teas",
             "en:coffee-drinks", "en:milk-coffee-drinks", "en:cooking-helpers", "en:jams", "en:baby-foods",
             "en:dietary-supplements", "en:cocoa-and-its-products", "en:fermented-milks", "en:sweetened-condensed-milks",
             "en:milk-powders", "en:soups", "en:meals"}
SKIP_NAME = re.compile(r"\b(iaurt|yogh?urt|kefir|sana|brânz|branz|cheese|unt|butter|oțet|otet|vinegar|sos|sauce|"
                       r"ciocolat|chocolate|înghețat|inghetat|ice cream|cafea|coffee|caffe|latte|cappuccino|cacao|"
                       r"cocoa|budinc|pudding|desert|jeleu|bomboan|praf|powder|condensat|lapte bătut|lapte batut|"
                       r"ayran|tzatziki)\b", re.I)

# Consumer brand printed on the label: folded alias -> display name. Longest alias wins when several match.
CANON = {
    # beer
    "ursus": "Ursus", "timisoreana": "Timișoreana", "bergenbier": "Bergenbier", "ciuc": "Ciuc", "silva": "Silva",
    "neumarkt": "Neumarkt", "golden brau": "Golden Brau", "stejar": "Stejar", "azuga": "Azuga", "noroc": "Noroc",
    "bucegi": "Bucegi", "skol": "Skol", "tuborg": "Tuborg", "heineken": "Heineken", "carlsberg": "Carlsberg",
    "staropramen": "Staropramen", "peroni": "Peroni", "stella artois": "Stella Artois", "becks": "Beck's",
    "beck s": "Beck's", "desperados": "Desperados", "csiki sor": "Csíki Sör", "zaganu": "Zăganu",
    "hop hooligans": "Hop Hooligans", "kozel": "Kozel", "pilsner urquell": "Pilsner Urquell", "holsten": "Holsten",
    "efes": "Efes", "corona": "Corona", "leffe": "Leffe", "hoegaarden": "Hoegaarden", "grimbergen": "Grimbergen",
    "gambrinus": "Gambrinus", "krusovice": "Krušovice", "paulaner": "Paulaner", "erdinger": "Erdinger",
    "warsteiner": "Warsteiner", "carpathian": "Carpathian",
    # wine / sparkling
    "jidvei": "Jidvei", "murfatlar": "Murfatlar", "cotnari": "Cotnari", "recas": "Recaș", "cricova": "Cricova",
    "purcari": "Purcari", "vincon": "Vincon", "sarica niculitel": "Sarica Niculițel", "budureasca": "Budureasca",
    "lacerta": "Lacerta", "serve": "SERVE", "ceptura": "Ceptura", "beciul domnesc": "Beciul Domnesc",
    "segarcea": "Segarcea", "tohani": "Tohani", "oprisor": "Crama Oprișor", "davino": "Davino",
    "domeniile tohani": "Domeniile Tohani", "dealu mare": "Dealu Mare", "castel bolovanu": "Castel Bolovanu",
    "sahateni": "Săhăteni", "liliac": "Liliac", "zarea": "Zarea", "rhein extra": "Rhein Extra", "angelli": "Angelli",
    "martini": "Martini", "cinzano": "Cinzano", "mionetto": "Mionetto", "freixenet": "Freixenet",
    "henkell": "Henkell", "bostavan": "Bostavan", "lion gri": "Lion Gri", "milestii mici": "Mileștii Mici",
    "byzantium": "Byzantium", "tamaioasa": None, "feteasca": None,
    # spirits / liqueur / aperitif
    "alexandrion": "Alexandrion", "unirea": "Unirea", "zetea": "Zetea", "pitoresti": "Pitorești",
    "stalinskaya": "Stalinskaya", "jack daniel s": "Jack Daniel's", "jack daniels": "Jack Daniel's",
    "johnnie walker": "Johnnie Walker", "jagermeister": "Jägermeister", "metaxa": "Metaxa", "finlandia": "Finlandia",
    "absolut": "Absolut", "gorbatschow": "Gorbatschow", "bols": "Bols", "campari": "Campari", "aperol": "Aperol",
    "jameson": "Jameson", "ballantine s": "Ballantine's", "ballantines": "Ballantine's", "chivas": "Chivas Regal",
    "bacardi": "Bacardi", "havana club": "Havana Club", "beefeater": "Beefeater", "gordon s": "Gordon's",
    "olmeca": "Olmeca", "sierra": "Sierra", "kahlua": "Kahlúa", "baileys": "Baileys", "amaretto disaronno": "Disaronno",
    "disaronno": "Disaronno", "cointreau": "Cointreau", "stock": "Stock", "nikolaus": "Nikolaus",
    "wyborowa": "Wyborowa", "smirnoff": "Smirnoff", "tullamore": "Tullamore D.E.W.", "grant s": "Grant's",
    "white horse": "White Horse", "pelinkovac": None, "bucovina": "Bucovina", "transilvania": None,
    "carpatica": None, "fernet": None,
    # water
    "borsec": "Borsec", "dorna": "Dorna", "aqua carpatica": "Aqua Carpatica", "izvorul alb": "Izvorul Alb",
    "izvorul minunilor": "Izvorul Minunilor", "perla harghitei": "Perla Harghitei", "biborteni": "Biborțeni",
    "tusnad": "Tușnad", "harghita": "Harghita", "zizin": "Zizin", "stanceni": "Stânceni",
    "roua muntilor": "Roua Munților", "keia": "Keia", "carpatina": "Carpatina", "rarau": "Rarău",
    "spring harghita": "Spring Harghita", "vatra dornei": "Vatra Dornei", "san benedetto": "San Benedetto",
    "evian": "Evian", "perrier": "Perrier", "vittel": "Vittel", "san pellegrino": "San Pellegrino",
    # juice / iced tea / soda / energy
    "prigat": "Prigat", "cappy": "Cappy", "tymbark": "Tymbark", "santal": "Santal", "granini": "Granini",
    "rauch": "Rauch", "hello": "Hello", "nestea": "Nestea", "lipton": "Lipton", "fuze tea": "Fuze Tea",
    "fuzetea": "Fuze Tea", "coca cola": "Coca-Cola", "pepsi": "Pepsi", "fanta": "Fanta", "sprite": "Sprite",
    "frutti fresh": "Frutti Fresh", "giusto": "Giusto", "schweppes": "Schweppes", "mirinda": "Mirinda",
    "7up": "7UP", "7 up": "7UP", "evervess": "Evervess", "mountain dew": "Mountain Dew", "fever tree": "Fever-Tree",
    "hell": "Hell", "burn": "Burn", "red bull": "Red Bull", "monster": "Monster", "rockstar": "Rockstar",
    "xixo": "XiXo", "tedi": "Tedi", "pfanner": "Pfanner", "toma": "Toma", "natur": None, "dr pepper": "Dr Pepper",
    "kinley": "Kinley", "ice tea": None, "cola": None,
    # syrups
    "monin": "Monin", "teisseire": "Teisseire", "1883": "1883", "da vinci": "Da Vinci", "hofigal": "Hofigal",
    "biofarm": "Biofarm", "fares": "Fares", "herbagetica": "Herbagetica", "zuegg": "Zuegg", "giffard": "Giffard",
    "routin": "Routin", "paturages": None,
    # dairy / cream / plant milk
    "napolact": "Napolact", "zuzu": "Zuzu", "la dorna": "LaDorna", "ladorna": "LaDorna", "covalact": "Covalact",
    "olympus": "Olympus", "albalact": "Albalact", "fulga": "Fulga", "pilos": "Pilos", "milli": "Milli",
    "lactate harghita": "Lactate Harghita", "alpro": "Alpro", "meggle": "Meggle", "oatly": "Oatly",
    "hochland": "Hochland", "president": "Président", "rarau lapte": "Rarău", "dorna lapte": "Dorna",
    "danone": "Danone", "milbona": "Milbona", "k classic": "K-Classic", "napoca": None, "fruttia": None,
    "lactima": "Lactima", "transavia": None, "tnuva": "Tnuva", "pauline": None, "parmalat": "Parmalat",
    "zott": "Zott", "muller": "Müller", "campina": "Campina", "lactag": None, "dr oetker": "Dr. Oetker",
    "pastoral": None, "delaco": None,
}
RETAILERS = {"kaufland", "lidl", "carrefour", "auchan", "mega image", "profi", "penny", "metro", "selgros",
             "cora", "freshful", "rewe", "aldi"}
COMPANY_MARKERS = re.compile(r"\b(s\.?a\.?|s\.?r\.?l\.?|srl|group|company|breweries|brewery|holding|services|"
                             r"international|ltd|gmbh|inc|europe|romania)\b", re.I)

# (host, params, label, kind, per-query cap). kind = "drink" (category from tags) or "neg" (not_ingredient).
# OFF product search goes through search-a-licious (search.openfoodfacts.org): the classic /api/v2/search answers
# anonymous clients with HTTP 503 "page accessible to users with an account" under load (seen 2026-12-24).
SAL = "sal"
SAL_URL = "https://search.openfoodfacts.org/search"
RO = 'countries:"en:romania"'


def _brand(tag: str, cap: int = 3) -> tuple:
    words = re.sub(r"-s$", "", tag).replace("-", " ")
    return (SAL, {"q": f'"{words}" AND {RO}'}, f"brand:{tag}", "drink", cap)


def _rocat(tag: str, cap: int = 25) -> tuple:
    return (SAL, {"q": f'categories:"en:{tag}" AND {RO}'}, f"ro:{tag}", "drink", cap)


BRAND_TAGS = [
    # beer
    "ciuc", "silva", "neumarkt", "stejar", "azuga", "golden-brau", "bucegi", "skol", "tuborg", "ursus",
    "timisoreana", "bergenbier", "csiki-sor", "zaganu", "hop-hooligans", "carlsberg", "heineken", "staropramen",
    "kozel", "peroni", "stella-artois", "desperados", "holsten", "efes",
    # wine / sparkling
    "jidvei", "cotnari", "cramele-recas", "recas", "murfatlar", "cricova", "purcari", "vincon", "sarica-niculitel",
    "budureasca", "lacerta", "serve", "ceptura", "beciul-domnesc", "segarcea", "davino", "zarea", "rhein-extra",
    "angelli", "martini", "bostavan", "milestii-mici",
    # spirits / liqueur / aperitif
    "alexandrion", "unirea", "zetea", "pitoresti", "stalinskaya", "jack-daniel-s", "johnnie-walker",
    "jagermeister", "metaxa", "finlandia", "gorbatschow", "campari", "jameson", "bacardi", "baileys", "kahlua",
    "stock", "nikolaus", "bols", "olmeca", "ballantine-s",
    # water
    "borsec", "dorna", "aqua-carpatica", "izvorul-alb", "izvorul-minunilor", "perla-harghitei", "biborteni",
    "tusnad", "harghita", "zizin", "stanceni", "bucovina", "keia", "roua-muntilor",
    # juice / iced tea / soda / energy
    "prigat", "cappy", "tymbark", "santal", "granini", "rauch", "hello", "nestea", "lipton", "fuze-tea",
    "coca-cola", "pepsi", "fanta", "sprite", "frutti-fresh", "giusto", "schweppes", "mirinda", "7up", "evervess",
    "hell", "burn", "red-bull", "monster", "xixo",
    # syrups
    "monin", "hofigal", "fares", "da-vinci-gourmet", "1883-maison-routin",
    # dairy / cream / plant milk
    "napolact", "zuzu", "la-dorna", "covalact", "olympus", "albalact", "fulga", "pilos", "milli",
    "lactate-harghita", "alpro", "meggle", "oatly", "lactima",
]
RO_CATS = ["beers", "lagers", "red-wines", "white-wines", "rose-wines", "sparkling-wines", "spirits", "vodkas",
           "whiskies", "brandies", "fruit-brandies", "gins", "rums", "liqueurs", "vermouths", "bitters", "ciders",
           "mineral-waters", "spring-waters", "juices", "nectars", "iced-teas", "colas", "sodas", "tonic-water",
           "energy-drinks", "syrups", "milks", "creams", "plant-based-milks",
           # tags that search-a-licious actually holds for Romania (probed 2026-12-24)
           "fruit-juices", "juices-and-nectars", "wines", "distilled-beverages", "alcoholic-beverages",
           "milk-substitutes"]
WORLD_CATS = [(SAL, {"q": f'categories:"en:{t}"'}, f"world:{t}", "drink", 15)
              for t in ("syrups", "vermouths", "cream-liqueurs", "ciders", "bitters", "vodkas", "whiskies", "gins",
                        "rums", "brandies", "liqueurs", "sparkling-wines", "aperitifs", "tequilas")]
NEG_QUERIES = [
    (SAL, {"q": f'categories:"en:biscuits" AND {RO}'}, "neg:biscuits", "neg", 3),
    (SAL, {"q": f'categories:"en:chips-and-fries" AND {RO}'}, "neg:chips", "neg", 3),
    (SAL, {"q": 'categories:"en:coffee-beans"'}, "neg:coffee-beans", "neg", 3),
    (SAL, {"q": f'categories:"en:candies" AND {RO}'}, "neg:candies", "neg", 3),
    (OPF, {"categories_tags_en": "medicines"}, "neg:medicines", "neg", 3),
    (OPF, {"categories_tags_en": "dietary-supplements"}, "neg:supplements", "neg", 3),
    (OPF, {"categories_tags_en": "dishwashing-liquids"}, "neg:dishwashing", "neg", 3),
    (OPF, {"categories_tags_en": "laundry-detergents"}, "neg:laundry", "neg", 3),
    (OPF, {"categories_tags_en": "household-cleaners"}, "neg:cleaners", "neg", 3),
    (OPF, {"categories_tags_en": "dishwashing-products"}, "neg:dishwashing-products", "neg", 3),
    (OPF, {"categories_tags_en": "cleaning-products"}, "neg:cleaning-products", "neg", 3),
    (OBF, {"categories_tags_en": "shampoos"}, "neg:shampoos", "neg", 3),
    (OBF, {"categories_tags_en": "toothpastes"}, "neg:toothpastes", "neg", 3),
    (OBF, {"categories_tags_en": "shower-gels"}, "neg:shower-gels", "neg", 3),
    (OBF, {"categories_tags_en": "creams"}, "neg:face-creams", "neg", 3),
]
QUERIES = [_brand(t) for t in BRAND_TAGS] + [_rocat(t) for t in RO_CATS] + WORLD_CATS + NEG_QUERIES
# Top-up only (after the first review): Romanian wine/spirit words without the country filter, more wine, syrup,
# liqueur and aperitif pools. Kept apart from QUERIES so `build` stays reproducible.
TOPUP_QUERIES = ([(SAL, {"q": f'"{w}"'}, f"text:{w}", "drink", 6) for w in (
    "feteasca", "tamaioasa", "busuioaca", "cotnari", "murfatlar", "jidvei", "recas", "purcari", "cricova",
    "vinars", "palinca", "tuica", "visinata", "lichior", "sirop", "vermut", "spumant")]
    + [(SAL, {"q": f'categories:"en:{t}"'}, f"world:{t}", "drink", 15) for t in (
        "red-wines", "white-wines", "rose-wines", "vermouth", "aperitif", "bitter", "cocktail-syrups",
        "fruit-syrups", "herbal-liqueurs", "fruit-liqueurs", "coffee-liqueurs")])
TOPUP_TARGET = {"wine": 12, "syrup": 6, "liqueur": 5, "vermouth_aperitif": 4, "juice": 10, "spirit": 12,
                "sparkling_wine": 6, "bitters": 1}

# (query, status, category, brand). Labels from the search intent; all reviewed on the contact sheet.
COMMONS = [
    ("Bergenbier beer", "recognized", "beer", "Bergenbier"), ("Silva beer Romania", "recognized", "beer", "Silva"),
    ("Ciuc Premium beer can", "recognized", "beer", "Ciuc"), ("Neumarkt beer", "recognized", "beer", "Neumarkt"),
    ("Purcari wine bottle", "recognized", "wine", "Purcari"), ("Cricova wine bottle", "recognized", "wine", "Cricova"),
    ("Recaș wine bottle", "recognized", "wine", "Recaș"), ("Jidvei bottle", "recognized", "wine", "Jidvei"),
    ("Prigat juice", "recognized", "juice", "Prigat"), ("Borsec bottle", "water", "water", "Borsec"),
    ("Aqua Carpatica bottle", "water", "water", "Aqua Carpatica"), ("Perla Harghitei", "water", "water", "Perla Harghitei"),
    ("Jägermeister bottle", "recognized", "liqueur", "Jägermeister"), ("Campari bottle", "recognized", "vermouth_aperitif", "Campari"),
    ("Aperol bottle", "recognized", "vermouth_aperitif", "Aperol"), ("Angostura bitters bottle", "recognized", "bitters", "Angostura"),
    ("Schweppes tonic bottle", "recognized", "soda_mixer", "Schweppes"), ("Red Bull can", "recognized", "energy_drink", "Red Bull"),
    ("Monin syrup bottle", "recognized", "syrup", "Monin"), ("Coca-Cola glass bottle", "recognized", "soda_mixer", "Coca-Cola"),
    ("pălincă", "recognized", "spirit", None), ("vișinată", "recognized", "liqueur", None),
    ("limes on a table", "recognized", "fresh_fruit", None), ("strawberries bowl", "recognized", "fresh_fruit", None),
    ("pineapple fruit", "recognized", "fresh_fruit", None), ("basil leaves", "recognized", "herb_spice", None),
    ("rosemary sprig", "recognized", "herb_spice", None), ("cinnamon sticks", "recognized", "herb_spice", None),
    ("ginger root", "recognized", "herb_spice", None),
    ("stapler office", "not_ingredient", None, None), ("pair of scissors", "not_ingredient", None, None),
    ("table lamp", "not_ingredient", None, None), ("sneakers shoes", "not_ingredient", None, None),
    ("smartphone on table", "not_ingredient", None, None),
]


# Commons categories (list=categorymembers does not depend on CirrusSearch, which answered "too busy" all day
# on 2026-12-24). (category, status, category, brand); also reviewed on the contact sheet.
COMMONS_CATS = [
    ("Ciuc Beer", "recognized", "beer", "Ciuc"), ("Borsec (mineral water)", "water", "water", "Borsec"),
    ("Țuică", "recognized", "spirit", None), ("Jägermeister", "recognized", "liqueur", "Jägermeister"),
    ("Campari", "recognized", "vermouth_aperitif", "Campari"), ("Aperol", "recognized", "vermouth_aperitif", "Aperol"),
    ("Schweppes", "recognized", "soda_mixer", "Schweppes"), ("Red Bull", "recognized", "energy_drink", "Red Bull"),
    ("Prigat", "recognized", "juice", "Prigat"), ("Jidvei (Company)", "recognized", "wine", "Jidvei"),
    ("Cinnamon sticks", "recognized", "herb_spice", None), ("Strawberries", "recognized", "fresh_fruit", None),
    ("Pineapples as food", "recognized", "fresh_fruit", None), ("Staplers", "not_ingredient", None, None),
    ("Scissors", "not_ingredient", None, None),
]


# ----------------------------------------------------------------------------------------------------------------- utils
def fold(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def product_key(brand: str | None, product: str | None) -> str:
    """Brand + product name without sizes/packaging words, for 'same product' checks across sets."""
    text = f"{fold(brand)} {fold(product)}"
    text = re.sub(r"\b\d+([.,]\d+)?\s*(ml|cl|l|g|kg|x|buc|pet|doza|sticla|can|bottle)?\b", " ", text)
    text = re.sub(r"\b(pet|doza|sticla|can|bottle|la|de|cu|si|the|and)\b", " ", text)
    words = text.split()
    return " ".join(sorted(set(words)))


def category_for(tags: list[str]) -> str | None:
    s = set(tags or [])
    for cands, cat in TAG_MAP:
        if any(t in s for t in cands):
            return cat
    return None


def canon_brand(product: str, brands: str) -> tuple[str | None, bool]:
    """Consumer brand on the label. Returns (brand, needs_review)."""
    hay_name, hay_brands = f" {fold(product)} ", f" {fold(brands)} "
    for hay in (hay_name, hay_brands):
        hits = [(len(alias), name) for alias, name in CANON.items() if name and f" {alias} " in hay]
        if hits:
            return max(hits)[1], False
    first = (brands or "").split(",")[0].strip()
    if not first:
        return None, True
    review = fold(first) in RETAILERS or bool(COMPANY_MARKERS.search(first))
    return first, review


def get_json(client: httpx.Client, url: str, params: dict, attempts: int = 6) -> dict | None:
    """JSON body, or None after retries (OFF sometimes answers 503 with an HTML page under load)."""
    for attempt in range(attempts):
        try:
            r = client.get(url, params=params, timeout=40)
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                body = r.json()
                err = body.get("error") if isinstance(body, dict) else None
                if not err:
                    return body
                print(f"  API error {err.get('code') if isinstance(err, dict) else err}; retrying", flush=True)
                time.sleep(20 + attempt * 20)
                continue
            if r.status_code == 429:
                wait = float(r.headers.get("retry-after") or 30 * (attempt + 1))
                print(f"  429, sleeping {wait:.0f}s", flush=True)
                time.sleep(min(wait, 180))
                continue
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(5 + attempt * 8)
    return None


def fetch_image(client: httpx.Client, url: str) -> Image.Image | None:
    for attempt in range(4):
        try:
            r = client.get(url, timeout=60, follow_redirects=True)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("retry-after") or 30 * (attempt + 1)))
                continue
            r.raise_for_status()
            return Image.open(io.BytesIO(r.content)).convert("RGB")
        except Exception:  # noqa: BLE001
            time.sleep(3 + attempt * 4)
    return None


def dhash(img: Image.Image) -> int:
    g = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = list(g.tobytes())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def load_exclusions(manifests: list[Path]) -> dict:
    ex = {"barcodes": set(), "ids": set(), "urls": set(), "keys": set(), "hashes": []}
    for m in manifests:
        rows = [json.loads(l) for l in m.read_text(encoding="utf-8").splitlines() if l.strip()]
        for r in rows:
            if r.get("barcode"):
                ex["barcodes"].add(str(r["barcode"]).lstrip("0"))
            ex["ids"].add(r["id"].removeprefix("blur_"))
            for k in ("sourceUrl", "pageUrl"):
                if r.get(k):
                    ex["urls"].add(r[k])
            for exp in (r.get("expected") or {}, r.get("expectedOriginal") or {}):
                if exp.get("product"):
                    ex["keys"].add(product_key(exp.get("brand"), exp.get("product")))
        # every image file on disk, including rows dropped from the manifest after review
        for f in sorted((m.parent / "images").glob("*.jpg")):
            try:
                ex["hashes"].append(dhash(Image.open(f)))
            except Exception:  # noqa: BLE001
                pass
    return ex


def near_dup(h: int, hashes: list[int], max_dist: int = 6) -> bool:
    return any(bin(h ^ o).count("1") <= max_dist for o in hashes)


# ----------------------------------------------------------------------------------------------------------------- fetch
def cache_name(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()) + ".json"


def do_fetch(out: Path, client: httpx.Client) -> None:
    cache = out / "_cache"
    cache.mkdir(parents=True, exist_ok=True)
    for host, params, label, kind, _cap in QUERIES + TOPUP_QUERIES:
        path = cache / cache_name(label)
        if path.exists():
            continue
        if host == SAL:
            data = get_json(client, SAL_URL, {**params, "page_size": 60, "sort_by": "-unique_scans_n",
                                              "fields": "code,product_name,brands,categories,image_front_url,quantity"})
            if data is not None:
                data = {"products": [{"code": h.get("code"), "product_name": h.get("product_name"),
                                      "brands": ", ".join(b.split(":", 1)[-1] for b in h.get("brands") or []),
                                      "categories_tags": h.get("categories") or [],
                                      "image_front_url": h.get("image_front_url"), "quantity": h.get("quantity")}
                                     for h in data.get("hits", [])]}
            host = OFF
        else:
            data = get_json(client, f"https://{host}/api/v2/search", {**params, "fields": FIELDS, "page_size": 50})
        if data is None:  # failed: no cache file, so the next fetch run retries it
            print(f"{label}: FAILED", flush=True)
            time.sleep(SEARCH_GAP_S)
            continue
        path.write_text(json.dumps({"host": host, "label": label, "kind": kind,
                                    "products": data.get("products", [])}, ensure_ascii=False), encoding="utf-8")
        print(f"{label}: {len(data.get('products', []))}", flush=True)
        time.sleep(2.0 if params.get("q") else SEARCH_GAP_S)
    for cat, status, category, brand in COMMONS_CATS:
        path = cache / ("commonscat_" + cache_name(cat))
        if path.exists():
            continue
        data = get_json(client, COMMONS_API, {
            "action": "query", "format": "json", "generator": "categorymembers", "gcmtitle": f"Category:{cat}",
            "gcmtype": "file", "gcmlimit": 15, "prop": "imageinfo", "iiprop": "url|extmetadata|mime",
            "iiurlwidth": 1024})
        if data is None:
            print(f"commons cat '{cat}': FAILED", flush=True)
            continue
        pages = [pg for pg in ((data.get("query") or {}).get("pages") or {}).values()
                 if ((pg.get("imageinfo") or [{}])[0].get("mime") or "").startswith("image/")]
        path.write_text(json.dumps({"query": f"Category:{cat}", "status": status, "category": category,
                                    "brand": brand, "pages": pages}, ensure_ascii=False), encoding="utf-8")
        print(f"commons cat '{cat}': {len(pages)}", flush=True)
        time.sleep(1.5)
    for query, status, category, brand in COMMONS:
        path = cache / ("commons_" + cache_name(query))
        if path.exists():
            continue
        data = get_json(client, COMMONS_API, {
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 12, "prop": "imageinfo",
            "iiprop": "url|extmetadata", "iiurlwidth": 1024}, attempts=2)
        if data is None:
            print(f"commons '{query}': FAILED", flush=True)
            continue
        pages = list(((data.get("query") or {}).get("pages") or {}).values())
        path.write_text(json.dumps({"query": query, "status": status, "category": category, "brand": brand,
                                    "pages": pages}, ensure_ascii=False), encoding="utf-8")
        print(f"commons '{query}': {len(pages)}", flush=True)
        time.sleep(1.5)


# ----------------------------------------------------------------------------------------------------------------- build
TARGET = {"beer": 14, "wine": 12, "sparkling_wine": 6, "spirit": 12, "liqueur": 4, "vermouth_aperitif": 3,
          "bitters": 1, "cider": 3, "water": 6, "juice": 10, "soda_mixer": 13, "energy_drink": 5, "syrup": 5,
          "dairy_cream": 12}
NEG_TARGET = 26
PER_BRAND = 2
COMMONS_PER_QUERY = 2


def candidates(out: Path, ex: dict, queries: list | None = None) -> tuple[list[dict], list[dict], Counter]:
    drinks, negs, why = [], [], Counter()
    seen_codes, seen_keys = set(), set()
    for host, _params, label, kind, cap in (queries or QUERIES):
        path = out / "_cache" / cache_name(label)
        if not path.exists():
            continue
        taken = 0
        cached = json.loads(path.read_text(encoding="utf-8"))
        host = cached["host"]
        for p in cached["products"]:
            if taken >= cap:
                break
            code = str(p.get("code") or "")
            name = (p.get("product_name_ro") or p.get("product_name") or "").strip()
            if not code or not name or not p.get("image_front_url"):
                why["incomplete"] += 1
                continue
            if code.lstrip("0") in ex["barcodes"] or f"off_{code}" in ex["ids"] or p["image_front_url"] in ex["urls"]:
                why["excluded:barcode/id/url"] += 1
                continue
            if code in seen_codes:
                continue
            tags = p.get("categories_tags") or []
            brand, review = canon_brand(name, p.get("brands") or "")
            if kind == "drink":
                if SKIP_TAGS & set(tags) or SKIP_NAME.search(name):
                    why["skipped:not a clean drink"] += 1
                    continue
                category = category_for(tags)
                if not category:
                    why["skipped:unmapped"] += 1
                    continue
            else:
                category = None
            key = product_key(brand, name)
            if key in ex["keys"]:
                why["excluded:same product name"] += 1
                continue
            if key in seen_keys:
                why["dup within v2"] += 1
                continue
            seen_codes.add(code)
            seen_keys.add(key)
            taken += 1
            row = {"code": code, "name": name, "brand": brand, "brandReview": review, "category": category,
                   "host": host, "query": label, "url": p["image_front_url"], "tags": tags,
                   "offBrands": p.get("brands") or ""}
            (drinks if kind == "drink" else negs).append(row)
    return drinks, negs, why


def make_row(c: dict, fid: str) -> dict:
    status = "not_ingredient" if c["category"] is None else ("water" if c["category"] == "water" else "recognized")
    row = {"id": fid, "file": f"images/{fid}.jpg", "sourceUrl": c["url"],
           "pageUrl": f"https://{c['host']}/product/{c['code']}", "licence": "CC BY-SA 3.0",
           "attribution": f"{c['host'].split('.')[1]} contributors",
           "expected": {"status": status, "category": c["category"],
                        "brand": c["brand"] if c["category"] else None,
                        "product": c["name"] if c["category"] else None},
           "barcode": c["code"], "split": "heldout", "source": "off" if c["host"] == OFF else c["host"].split(".")[1],
           "query": c["query"], "offBrands": c["offBrands"]}
    if c["brandReview"] and c["category"]:
        row["review"] = True
        row["reviewNote"] = "brand from OFF looks like a company or retailer; check the label"
    return row


def save(img: Image.Image, path: Path) -> None:
    img = img.copy()
    img.thumbnail((1280, 1280))
    img.save(path, "JPEG", quality=90)


def do_build(out: Path, ex: dict, client: httpx.Client, seed: int) -> None:
    (out / "images").mkdir(parents=True, exist_ok=True)
    drinks, negs, why = candidates(out, ex)
    rng = random.Random(seed)          # drinks only: changing the negative pool must not reshuffle drinks
    rng.shuffle(drinks)
    random.Random(seed + 1).shuffle(negs)
    rows: list[dict] = []
    per_cat, per_brand = Counter(), Counter()
    hashes = list(ex["hashes"])

    def take(c: dict, fid: str) -> bool:
        path = out / "images" / f"{fid}.jpg"
        img = Image.open(path).convert("RGB") if path.exists() else fetch_image(client, c["url"])
        if not path.exists():
            time.sleep(IMAGE_GAP_S)
        if img is None or min(img.size) < 200:
            why["image missing/small"] += 1
            return False
        h = dhash(img)
        if near_dup(h, hashes):
            why["excluded:near-identical image"] += 1
            return False
        hashes.append(h)
        if not path.exists():
            save(img, path)
        return True

    # Romanian-brand queries first so local products fill the targets before international ones.
    drinks.sort(key=lambda c: ({"brand": 0, "ro": 1}.get(c["query"].split(":")[0], 2), rng.random()))
    for c in drinks:
        cat = c["category"]
        bkey = (cat, fold(c["brand"]))
        if per_cat[cat] >= TARGET.get(cat, 0) or per_brand[bkey] >= PER_BRAND:
            continue
        if take(c, f"off_{c['code']}"):
            per_cat[cat] += 1
            per_brand[bkey] += 1
            rows.append(make_row(c, f"off_{c['code']}"))
    neg_by_q = Counter()
    for c in negs:
        if len([r for r in rows if r["expected"]["status"] == "not_ingredient"]) >= NEG_TARGET - 4:
            break
        if neg_by_q[c["query"]] >= 3:
            continue
        fid = f"{ {OFF: 'off', OPF: 'opf', OBF: 'obf'}[c['host']] }_{c['code']}"
        if take(c, fid):
            neg_by_q[c["query"]] += 1
            rows.append(make_row(c, fid))

    for path in sorted((out / "_cache").glob("commons*.json")):
        q = json.loads(path.read_text(encoding="utf-8"))
        taken = 0
        for page in q["pages"]:
            if taken >= COMMONS_PER_QUERY:
                break
            fid = f"wm_{page.get('pageid')}"
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            licence = meta.get("LicenseShortName", {}).get("value", "")
            low = licence.lower()
            if not low.startswith(FREE_LICENCES) or "-nc" in low or "-nd" in low or "fair" in low:
                why["commons:non-free licence"] += 1
                continue
            if fid in ex["ids"] or info.get("descriptionurl") in ex["urls"]:
                why["excluded:commons file"] += 1
                continue
            if any(r["id"] == fid for r in rows):
                continue
            url = info.get("thumburl") or info.get("url")
            c = {"url": url}
            if not url or not take(c, fid):
                continue
            taken += 1
            artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:200]
            rows.append({"id": fid, "file": f"images/{fid}.jpg", "sourceUrl": url,
                         "pageUrl": info.get("descriptionurl", ""), "licence": licence,
                         "attribution": artist or "Wikimedia Commons contributor",
                         "expected": {"status": q["status"], "category": q["category"], "brand": q["brand"],
                                      "product": None},
                         "barcode": None, "split": "heldout", "source": "commons", "query": q["query"],
                         "review": True, "reviewNote": "label from the search intent; check the photo"})

    blur_src = [r for r in rows if r["source"] == "off" and r["expected"]["status"] == "recognized"]
    for src in random.Random(seed + 2).sample(blur_src, min(5, len(blur_src))):
        fid = f"blur_{src['id']}"
        Image.open(out / src["file"]).filter(ImageFilter.GaussianBlur(radius=18)).save(
            out / "images" / f"{fid}.jpg", "JPEG", quality=80)
        rows.append({**src, "id": fid, "file": f"images/{fid}.jpg", "barcode": None, "source": "blur",
                     "notes": "Gaussian blur r=18 (derived work, same licence)", "review": False,
                     "expected": {"status": "unclear", "category": None, "brand": None, "product": None}})
    (out / "manifest.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                                        encoding="utf-8")
    print(f"{len(rows)} rows -> {out / 'manifest.jsonl'}")
    print("per category:", dict(Counter(r["expected"]["category"] for r in rows)))
    print("per status:", dict(Counter(r["expected"]["status"] for r in rows)))
    print("skips:", dict(why))


# ----------------------------------------------------------------------------------------------------------------- check
def do_topup(out: Path, ex: dict, client: httpx.Client, seed: int) -> None:
    """Add rows for categories that ended under TOPUP_TARGET after the review. Rows already in the manifest or in
    the pre-review snapshot (_manifest.prereview.jsonl, i.e. reviewed and dropped) are never re-added."""
    manifest = out / "manifest.jsonl"
    rows = [json.loads(l) for l in manifest.read_text(encoding="utf-8").splitlines() if l.strip()]
    snap = out / "_manifest.prereview.jsonl"
    seen_rows = rows + ([json.loads(l) for l in snap.read_text(encoding="utf-8").splitlines() if l.strip()]
                        if snap.exists() else [])
    for r in seen_rows:
        ex["ids"].add(r["id"])
        if r.get("barcode"):
            ex["barcodes"].add(str(r["barcode"]).lstrip("0"))
        if r["expected"].get("product"):
            ex["keys"].add(product_key(r["expected"].get("brand"), r["expected"]["product"]))
        if (out / r["file"]).exists():
            ex["hashes"].append(dhash(Image.open(out / r["file"])))
    drinks, _negs, why = candidates(out, ex, TOPUP_QUERIES + QUERIES)
    rng = random.Random(seed + 3)
    drinks.sort(key=lambda c: ({"text": 0, "brand": 0, "ro": 1}.get(c["query"].split(":")[0], 2), rng.random()))
    per_cat = Counter(r["expected"]["category"] for r in rows)
    per_brand = Counter((r["expected"]["category"], fold(r["expected"].get("brand"))) for r in rows)
    added = []
    for c in drinks:
        cat = c["category"]
        if per_cat[cat] >= TOPUP_TARGET.get(cat, 0) or per_brand[(cat, fold(c["brand"]))] >= PER_BRAND:
            continue
        fid = f"off_{c['code']}"
        path = out / "images" / f"{fid}.jpg"
        img = Image.open(path).convert("RGB") if path.exists() else fetch_image(client, c["url"])
        if not path.exists():
            time.sleep(IMAGE_GAP_S)
        if img is None or min(img.size) < 200:
            continue
        h = dhash(img)
        if near_dup(h, ex["hashes"]):
            why["excluded:near-identical image"] += 1
            continue
        ex["hashes"].append(h)
        if not path.exists():
            save(img, path)
        row = make_row(c, fid)
        row["review"] = True
        row["topup"] = True
        added.append(row)
        per_cat[cat] += 1
        per_brand[(cat, fold(c["brand"]))] += 1
    # snapshot grows with the new rows so a later top-up never re-adds what the review drops
    with snap.open("a", encoding="utf-8") as fh:
        for r in added:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    manifest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows + added) + "\n", encoding="utf-8")
    print(f"top-up added {len(added)}: {dict(Counter(r['expected']['category'] for r in added))}")


def do_check(out: Path, manifests: list[Path]) -> None:
    """Independent overlap check of the finished manifest against the excluded sets."""
    ex = load_exclusions(manifests)
    rows = [json.loads(l) for l in (out / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    hits = Counter()
    own = []
    for r in rows:
        if r.get("barcode") and str(r["barcode"]).lstrip("0") in ex["barcodes"]:
            hits["barcode"] += 1
        if r["id"].removeprefix("blur_") in ex["ids"]:
            hits["id"] += 1
        if r.get("sourceUrl") in ex["urls"] or (r.get("pageUrl") and r["pageUrl"] in ex["urls"]):
            hits["url"] += 1
        e = r["expected"]
        if e.get("product") and product_key(e.get("brand"), e["product"]) in ex["keys"]:
            hits["product name"] += 1
        h = dhash(Image.open(out / r["file"]))
        if r["source"] != "blur":
            if near_dup(h, ex["hashes"]):
                hits["image"] += 1
            own.append(h)
    md5 = Counter(hashlib.md5((out / r["file"]).read_bytes()).hexdigest() for r in rows)
    print(f"{len(rows)} rows; overlap with {', '.join(str(m) for m in manifests)}: {dict(hits) or 0}; "
          f"duplicate files inside v2: {sum(v - 1 for v in md5.values())}")


def do_sheets(out: Path) -> None:
    rows = [json.loads(l) for l in (out / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sheet_dir = out / "_sheets"
    sheet_dir.mkdir(exist_ok=True)
    cell, cols, per = 240, 5, 20
    for n in range(0, len(rows), per):
        chunk = rows[n:n + per]
        sheet = Image.new("RGB", (cols * cell, ((len(chunk) + cols - 1) // cols) * (cell + 40)), "white")
        draw = ImageDraw.Draw(sheet)
        for i, r in enumerate(chunk):
            img = Image.open(out / r["file"]).convert("RGB")
            img.thumbnail((cell - 8, cell - 8))
            x, y = (i % cols) * cell, (i // cols) * (cell + 40)
            sheet.paste(img, (x + 4, y + 4))
            e = r["expected"]
            draw.text((x + 4, y + cell - 2), f"{n + i}:{r['id'][:22]}", fill="black")
            draw.text((x + 4, y + cell + 12), f"{e['status'][:5]} {e['category'] or ''} {fold(e['brand'])[:14]}", fill="blue")
        sheet.save(sheet_dir / f"sheet_{n // per:02d}.jpg", quality=85)
    print(f"sheets -> {sheet_dir}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["fetch", "build", "topup", "check", "sheets"])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--exclude", type=Path, action="append", help="manifest.jsonl to stay disjoint from (repeatable)")
    ap.add_argument("--seed", type=int, default=24)
    args = ap.parse_args()
    manifests = args.exclude or DEFAULT_EXCLUDE
    if args.phase == "sheets":
        return do_sheets(args.out)
    if args.phase == "check":
        return do_check(args.out, manifests)
    with httpx.Client(headers={"User-Agent": UA}) as client:
        if args.phase == "fetch":
            do_fetch(args.out, client)
        else:
            (do_topup if args.phase == "topup" else do_build)(args.out, load_exclusions(manifests), client, args.seed)


if __name__ == "__main__":
    main()
