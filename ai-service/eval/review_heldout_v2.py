"""Data-curator blind review of D:\\AI\\datasets\\heldout-ro-v2 (2026-12-24), BEFORE any model ran on the set.

Every row was looked at on the contact sheets (`build_heldout_v2.py sheets`). Labels come from the OFF product name,
OFF category tags and the printed label; never from a model answer.
- DROP: unreadable/irrelevant photos, people or private-home interiors, vandalised OFF entries, non-drinks that are
  not clear negatives, unknown label brand, and second copies of the same brand/design inside v2.
- FIXES: consumer brand on the label instead of the OFF company/retailer/typo, wrong OFF names, blind category fixes
  (pickles and a children's paracetamol syrup that OFF filed as drinks/syrups are refused), acceptCategories where
  two categories are both right (radlers, juice drinks, ready-to-drink gin & tonic, gentian aperitif...).
- COMMONS_KEEP: only Commons photos that clearly show the labelled thing and no people.
Dropped rows leave the manifest (image files stay on disk, unused). Idempotent: run after every `build`.

Usage (from ai-service/): python -I eval/review_heldout_v2.py
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

MANIFEST = Path(r"D:\AI\datasets\heldout-ro-v2\manifest.jsonl")
NOT_INGREDIENT = {"status": "not_ingredient", "category": None, "brand": None, "product": None}
BEER_MIX = ["beer", "soda_mixer"]
JUICE_DRINK = ["juice", "soda_mixer"]

DROP = {
    "off_5942204005670": "Pepsi Zero in a living room (private home); Pepsi stays via another row",
    "off_5942325003777": "shrink-wrapped pack, no readable label",
    "off_5942016301212": "only the barcode side of the can is visible",
    "off_3274080005002": "vandalised OFF entry (name 'euureu', photo of a coffee cup)",
    "off_5941028003756": "brand not readable on the label",
    "off_4335619379114": "third Solevita juice; brand balance",
    "off_5941963004153": "bottle tiny on a table, a person in the background",
    "off_5200132754573": "label unreadable, unknown brand",
    "off_4388441127156": "back of the bottle in a living room (private home)",
    "off_3123023586157": "Griottines: cherries in kirsch, a fruit jar, not a clear drink or negative",
    "off_8001110016303": "a person in the background",
    "off_0674545000865": "second Don Julio; brand balance",
    "off_20419820": "OFF brand is a typo ('Lidel'), label brand not readable",
    "off_5053990101597": "second Pringles",
    "off_80052043": "second Tic Tac",
    "off_3261341001744": "second Méo coffee",
    # top-up round 1
    "off_4056489026532": "label brand not readable",
    "off_8000420742193": "private-home interior around the bottle",
    "off_5941875906316": "same Olympus orange juice design as off_5941875906279",
    "off_4056489927716": "private-home kitchen around the bottle",
    "off_3175528450242": "cooking-wine pack ('en cuisine'), ambiguous",
    "off_20065300": "label brand not readable",
    "off_5601989001412": "back label only",
    "off_0721733002573": "second Patrón; brand balance",
    # top-up round 2
    "off_4304493263420": "label brand not readable",
    "off_20041953": "back label only",
}
# id -> (expected fields to update, acceptCategories or None, note)
FIXES = {
    "off_5942105008800": ({}, BEER_MIX, "Ciuc Radler: beer mix"),
    "off_5942105007094": ({}, BEER_MIX, "Ciuc Radler 0.0 %: beer mix"),
    "off_5942070007013": ({}, BEER_MIX + ["juice"], "Fresh 0.0: beer mixed with juice"),
    "off_5942325002268": ({}, JUICE_DRINK, "Tymbark green apple: juice drink"),
    "off_59493037": ({}, ["soda_mixer"], "Bucovina Fructată: flavoured water is soda_mixer (taxonomy rule 2)"),
    "off_5942289002847": ({}, JUICE_DRINK, "Ciao peach: nectar drink"),
    "off_5941355015231": ({"product": "Fulga lapte cu ciocolată"}, None, "chocolate milk carton"),
    "off_87126068": ({"product": "Schweppes Tangerine"}, None, "OFF name was Bulgarian; label reads Tangerine"),
    "off_5942105000927": ({"product": "Heineken Premium Quality"}, None, "OFF name was just 'Bere'"),
    "off_4304493266490": ({"product": "Solevita Orange Direct Juice"}, None, "OFF name was Bulgarian"),
    "off_5941133003641": ({"brand": "Prodlacta", "product": "Prodlacta lapte de la munte"}, None, "brand missing in OFF"),
    "off_5941494000617": ({"brand": "Laurul", "product": "Laurul sirop natural de căpșuni"}, None, "label brand"),
    "off_4770237041065": ({"brand": "Dvaro"}, None, "label brand"),
    "off_5942105011916": ({"brand": "Amstel", "product": "Amstel"}, None, "brand missing in OFF"),
    "off_5904730983907": ({"brand": "Hemp Energy", "product": "Hemp Energy Drink"}, None, "label brand (OFF: company)"),
    "off_5942070003596": ({"brand": "Stella Artois"}, None, "OFF brand field was wrong"),
    "off_4056489695370": ({"brand": "Vemondo"}, None, "plant milk = dairy_cream (taxonomy)"),
    "off_5941963004092": ({"brand": "Ceptura", "product": "Cervus Cepturum Fetească Neagră & Merlot"}, None,
                          "Crama Ceptura label"),
    "off_5942105009173": ({"brand": "Desperados"}, None, "tequila-flavoured beer"),
    "off_5949026104246": ({"brand": "Freeway"}, None, "Freeway Cola (Lidl label brand)"),
    "off_5942045380240": ({"brand": "Somersby", "product": "Somersby Pere"}, None, "brand missing in OFF"),
    "off_5942045380202": ({"brand": "Somersby", "product": "Somersby Mere"}, None, "brand missing in OFF"),
    "off_5000291025756": ({"brand": "Tanqueray"}, ["spirit", "soda_mixer"], "ready-to-drink gin & tonic"),
    "off_8431876114317": ({"brand": "Los Aztecas", "product": "Los Aztecas Tequila"}, None,
                          "label brand (OFF: retailer)"),
    "off_3147699116630": ({"brand": "Rivière du Mât"}, ["spirit", "liqueur"], "rum arrangé (rum with coconut)"),
    "off_4809015157480": ({"brand": "Don Papa", "product": "Don Papa Baroko"}, None, "label brand (OFF: company)"),
    "off_7630040400695": ({"brand": "Bosford"}, None, ""),
    "off_3114080034057": ({"brand": "Louis Roederer", "product": "Louis Roederer Champagne Rosé"}, None, ""),
    "off_5099873001370": ({}, ["liqueur", "spirit"], "Tennessee Honey: whiskey liqueur"),
    "off_3416140120572": ({"brand": "Jaillance", "product": "Jaillance Clairette de Die"}, None, ""),
    "off_20037611": ({"brand": "Alliance", "product": "Alliance Brut"}, None, ""),
    "off_3043700103715": ({"brand": "Mumm", "product": "G.H. Mumm Cordon Rouge Brut"}, None, ""),
    "off_3049610004104": ({"brand": "Veuve Clicquot"}, None, "OFF brand field was a category"),
    "off_13654338": ({"brand": "Damoiseau", "product": "Damoiseau Rhum Blanc 50°"}, None, "brand missing in OFF"),
    "off_5012427310704": (NOT_INGREDIENT, None, "gin-pickled gherkins: pickles are refused (taxonomy rule 3)"),
    "off_5944704006522": (NOT_INGREDIENT, None, "BioFlu Baby: children's paracetamol syrup, a medicine"),
    "off_5948562510894": ({}, None, "alcohol-free beer is still beer (abv 0)"),
    # top-up round 1
    "off_3560070563166": ({"brand": "Carrefour", "product": "Carrefour Pur Sirop d'Érable"}, None, "retailer label brand"),
    "off_3560071549787": ({"brand": "Carrefour", "product": "Carrefour Bio Sirop d'Agave"}, None, "retailer label brand"),
    "off_8590421073810": ({"brand": "Nature's Promise"}, None, "date syrup (sweetener syrup)"),
    "off_5942321000534": ({"product": "Cappy Pulpy Grapefruit"}, JUICE_DRINK, "Cappy Pulpy: juice drink"),
    "off_3047102094022": ({"category": "vermouth_aperitif", "brand": "Suze", "product": "Suze"},
                          ["vermouth_aperitif", "liqueur", "bitters"], "gentian aperitif"),
    "off_0721733000159": ({"brand": "Patrón", "product": "Patrón Reposado"}, None, "brand missing in OFF"),
    "off_8410261172002": ({"brand": "Arribeño"}, None, ""),
    "off_3211209123903": ({"brand": "Plessis-Duval", "product": "Plessis-Duval Cabernet d'Anjou"}, None,
                          "rosé bag-in-box"),
    # top-up round 2
    "off_5942289006173": ({"product": "Tymbark Cool Ananas"}, JUICE_DRINK, "Tymbark Cool: juice drink"),
    "off_8410302107697": ({"product": "Campo Viejo Rioja Reserva"}, None, ""),
    "off_3280544040060": ({"brand": "Estandon"}, None, "brand missing in OFF"),
    "off_5010327755014": ({"product": "Hendrick's Gin"}, None, ""),
    "off_8411767281045": ({"product": "Abadía Mantrús Verdejo"}, None, ""),
    "off_3175529649478": ({"product": "La Villageoise vin blanc bio"}, None, ""),
}
COMMONS_KEEP = {
    "wm_199242044": {"brand": "Bergenbier"},            # Bergenbier paper label
    "wm_170458144": {"brand": "Aperol"},                # Aperol bottle (found in Category:Campari)
    "wm_89395092": {"brand": "Campari"},                # Campari bottle
    "wm_57149754": {"brand": "Jägermeister"},           # Jägermeister bottles
    "wm_111268522": {"brand": "Purcari"},               # Negru de Purcari bottle
    "wm_67514333": {"brand": "Csíki Sör"},              # beer glass etched Csíki Sör (Commons cat says Ciuc)
    "wm_46457058": {}, "wm_63372512": {},               # ginger root, cinnamon sticks
    "wm_162818395": {}, "wm_127038445": {}, "wm_4445613": {},  # pineapple, pineapple pieces, strawberries
    "wm_57000953": {}, "wm_64007778": {},               # staplers
    "wm_196852472": {}, "wm_193488407": {},             # table lamps
}


def main() -> None:
    rows = [json.loads(line) for line in MANIFEST.read_text(encoding="utf-8").splitlines() if line.strip()]
    kept, dropped = [], Counter()
    for row in rows:
        rid = row["id"]
        if rid in DROP or (row["source"] == "commons" and rid not in COMMONS_KEEP):
            dropped[row["source"]] += 1
            continue
        if row["source"] == "blur" and rid.removeprefix("blur_") in DROP:
            dropped["blur"] += 1
            continue
        row.setdefault("expectedOriginal", dict(row["expected"]))
        exp = row["expected"]
        if rid in COMMONS_KEEP:
            exp.update(COMMONS_KEEP[rid])
        if rid in FIXES:
            fields, accept, note = FIXES[rid]
            exp.update(fields)
            if accept:
                row["acceptCategories"] = accept
            if note:
                row["reviewNote"] = note
        if exp.get("brand") and exp["brand"] == exp["brand"].lower():
            exp["brand"] = exp["brand"].title()   # 'tanqueray' -> 'Tanqueray' (matching is case-insensitive anyway)
        row["review"] = False
        row.setdefault("reviewNote", "checked on the contact sheet 2026-12-24")
        if row.get("reviewNote", "").startswith(("label from the search intent", "brand from OFF looks")):
            row["reviewNote"] = "checked on the contact sheet 2026-12-24"
        kept.append(row)
    MANIFEST.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + "\n", encoding="utf-8")
    print(f"kept {len(kept)} rows, dropped {dict(dropped)}")
    print("per status:", dict(Counter(r["expected"]["status"] for r in kept)))
    print("per category:", dict(Counter(r["expected"]["category"] for r in kept)))
    print("per source:", dict(Counter(r["source"] for r in kept)))
    print("per licence:", dict(Counter(r["licence"] for r in kept)))


if __name__ == "__main__":
    main()
