import httpx

from tests.conftest import jpeg_b64

GOOD = {"readable": True, "isDrinkIngredient": True, "isPlainWater": False, "category": "spirit",
        "brand": "Bombay Sapphire", "product": "London Dry Gin", "style": "London dry gin",
        "abv": 40, "volumeMl": 700, "confidence": 0.92}


def scan(client, **body):
    payload = {"schemaVersion": "1", "imageBase64": jpeg_b64(), "mimeType": "image/jpeg", "language": "en"}
    payload.update(body)
    return client.post("/v1/scan", json=payload)


def test_recognized_spirit(client_factory, fake):
    fake.replies.append(GOOD)
    with client_factory() as c:
        r = scan(c)
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "recognized" and data["suggestBarcode"] is False
    assert data["item"]["isAlcoholic"] is True and data["item"]["category"] == "spirit"
    assert data["schemaVersion"] == "1"
    sent = fake.requests[0]
    assert sent["format"]["type"] == "object" and sent["messages"][1]["images"]


def test_low_confidence_suggests_barcode(client_factory, fake):
    fake.replies.append({**GOOD, "confidence": 0.3})
    with client_factory() as c:
        data = scan(c).json()
    assert data["status"] == "low_confidence" and data["suggestBarcode"] is True and data["item"]


def test_water_is_recognised_without_recipes(client_factory, fake):
    fake.replies.append({**GOOD, "category": "water", "isPlainWater": True, "abv": None, "brand": "Borsec"})
    with client_factory() as c:
        data = scan(c).json()
    assert data["status"] == "water" and data["item"]["isAlcoholic"] is False


def test_not_ingredient(client_factory, fake):
    fake.replies.append({**GOOD, "isDrinkIngredient": False, "category": None})
    with client_factory() as c:
        data = scan(c).json()
    assert data["status"] == "not_ingredient" and data["item"] is None and data["suggestBarcode"] is False


def test_unreadable_is_unclear(client_factory, fake):
    fake.replies.append({**GOOD, "readable": False, "isDrinkIngredient": False, "category": None})
    with client_factory() as c:
        data = scan(c).json()
    assert data["status"] == "unclear" and data["suggestBarcode"] is True


def test_energy_drink_flag_and_zero_beer(client_factory, fake):
    fake.replies.append({**GOOD, "category": "energy_drink", "abv": None})
    fake.replies.append({**GOOD, "category": "beer", "abv": 0.0})
    with client_factory() as c:
        energy = scan(c).json()
        beer = scan(c).json()
    assert energy["item"]["flags"] == ["energy_drink", "contains_caffeine"]
    assert beer["item"]["isAlcoholic"] is False


def test_rejects_wrong_signature(client_factory, fake):
    with client_factory() as c:
        r = scan(c, mimeType="image/png")
    assert r.status_code == 400 and r.json()["error"]["code"] == "image_invalid"


def test_rejects_bad_schema_without_echo(client_factory):
    with client_factory() as c:
        r = c.post("/v1/scan", json={"schemaVersion": "2", "imageBase64": "secretsecretsecret", "mimeType": "image/jpeg"})
    assert r.status_code == 422 and "secret" not in r.text


def test_model_errors_map_to_codes(client_factory, fake):
    fake.replies.append("not json")
    fake.replies.append(httpx.ReadTimeout("slow"))
    with client_factory() as c:
        assert scan(c).json()["error"]["code"] == "model_invalid_output"
        r = scan(c)
        assert r.status_code == 504 and r.json()["error"]["code"] == "model_timeout"
    fake.status = 404
    with client_factory() as c:
        r = scan(c)
    assert r.status_code == 503 and r.json()["error"]["code"] == "model_unavailable"


def test_token_required_when_set(client_factory, fake):
    fake.replies.append(GOOD)
    with client_factory(token="t0ken") as c:
        assert scan(c).status_code == 401
        assert c.get("/health").status_code == 200
        payload = {"schemaVersion": "1", "imageBase64": jpeg_b64(), "mimeType": "image/jpeg"}
        assert c.post("/v1/scan", json=payload, headers={"X-AI-Service-Token": "t0ken"}).status_code == 200


def test_health(client_factory, fake):
    with client_factory() as c:
        assert c.get("/v1/health").json()["status"] == "ok"
    fake.models = []
    with client_factory() as c:
        data = c.get("/health").json()
    assert data["status"] == "degraded" and data["ollama"] is False


def test_ocr_abv_and_volume_parsing():
    from app.imaging import abv_from_text, volume_from_text
    assert abv_from_text(["LONDON DRY GIN", "40% vol"]) == 40
    assert abv_from_text(["100% juice"]) is None
    assert abv_from_text(["alc. 4,5% vol"]) == 4.5
    assert volume_from_text(["70 cl"]) == 700
    assert volume_from_text(["0,5 L"]) == 500


def test_rejects_oversized_dimensions_before_decoding(client_factory, fake):
    import base64
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("L", (9000, 8), 0).save(buf, "PNG")  # tiny file, too wide
    with client_factory() as c:
        r = c.post("/v1/scan", json={"schemaVersion": "1", "imageBase64": base64.b64encode(buf.getvalue()).decode(),
                                     "mimeType": "image/png"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "image_invalid"
    assert fake.requests == []


def test_second_pass_runs_only_when_unsure_and_keeps_the_better_answer(client_factory, fake):
    unsure = {**GOOD, "confidence": 0.4}
    better = {**GOOD, "brand": "Tanqueray", "confidence": 0.9}
    fake.replies.extend([unsure, better])
    with client_factory(second_pass_model="big:test") as c:
        data = scan(c).json()
    assert data["status"] == "recognized" and data["item"]["brand"] == "Tanqueray"
    assert data["model"] == "vision:test+big:test" and data["timings"]["secondPassMs"] >= 0
    assert [r["model"] for r in fake.requests] == ["vision:test", "big:test"]
    assert fake.requests[1]["keep_alive"] == "2m"


def test_second_pass_not_better_or_failing_keeps_the_first(client_factory, fake):
    fake.replies.extend([{**GOOD, "confidence": 0.4}, {**GOOD, "readable": False, "isDrinkIngredient": False, "category": None}])
    with client_factory(second_pass_model="big:test") as c:
        assert scan(c).json()["status"] == "low_confidence"
    fake.replies.extend([{**GOOD, "confidence": 0.4}, "not json"])
    with client_factory(second_pass_model="big:test") as c:
        assert scan(c).json()["status"] == "low_confidence"


def test_no_second_pass_when_the_first_is_confident(client_factory, fake):
    fake.replies.append(GOOD)
    with client_factory(second_pass_model="big:test") as c:
        assert scan(c).json()["timings"]["secondPassMs"] == 0
    assert len(fake.requests) == 1


def test_second_pass_over_budget_returns_the_first_answer(client_factory, fake):
    import asyncio

    fake.replies.append({**GOOD, "readable": False, "isDrinkIngredient": False, "category": None})
    original = fake.handler

    async def slow(request):
        if b'"big:test"' in request.content:
            await asyncio.sleep(3)
        return original(request)

    fake.handler = slow
    fake.replies.append(GOOD)
    with client_factory(second_pass_model="big:test", second_pass_budget_s=2.1) as c:
        data = scan(c).json()
    assert data["status"] == "unclear" and data["suggestBarcode"] is True
    assert 2000 <= data["timings"]["secondPassMs"] < 3000


def test_category_code_is_not_a_style(client_factory, fake):
    fake.replies.append({**GOOD, "category": "soda_mixer", "style": "soda_mixer"})
    with client_factory() as c:
        assert scan(c).json()["item"]["style"] is None


def test_second_pass_skipped_when_the_scan_budget_is_used_up(client_factory, fake, monkeypatch):
    from app import pipeline
    monkeypatch.setattr(pipeline, "SCAN_TOTAL_BUDGET_S", 0.5)  # as if decode + OCR + first pass took ~17 s
    fake.replies.append({**GOOD, "confidence": 0.3})
    with client_factory(second_pass_model="big:test") as c:
        data = scan(c).json()
    assert data["status"] == "low_confidence" and data["timings"]["secondPassMs"] == 0
    assert [r["model"] for r in fake.requests] == ["vision:test"]


# ── Regression: rc2 e2e H3 (non-drinks shown as "could not read this photo") and M3 (invented style, price as volume)
def _build(raw, ocr_lines):
    from app.pipeline import build_scan_result
    from app.schemas import ScanTimings
    from tests.conftest import make_settings
    return build_scan_result(raw, ocr_lines, make_settings(), "vision:test", ScanTimings(ocrMs=1, visionMs=1, totalMs=2))


NON_DRINK = {"readable": False, "isDrinkIngredient": False, "isPlainWater": False, "category": None,
             "brand": "belVita", "product": "ORIGINAL", "style": "Mic dejun / Breakfast", "abv": None,
             "volumeMl": None, "confidence": 0.1}
BLURRY = {**NON_DRINK, "brand": None, "product": None, "style": None, "confidence": 0.0}
CAPPY = {"readable": True, "isDrinkIngredient": True, "isPlainWater": False, "category": "juice", "brand": "Cappy",
         "product": "Pulpy Piersici", "style": "apple juice with pulp", "abv": None, "volumeMl": 1050,
         "confidence": 0.95}


def test_sharp_non_drink_the_model_calls_unreadable_is_not_ingredient():
    # Raw qwen3-vl:4b answer for the Belvita photo: "readable": false although OCR read the pack.
    r = _build(NON_DRINK, ["RETETANOUA", "belVita", "ORIGINAL", "Micdejun/Breakfast", "CIOCOLATA"])
    assert r.status == "not_ingredient" and r.item is None and r.suggestBarcode is False
    # A product name found in the OCR text counts as well (accents and spaces folded).
    r = _build({**NON_DRINK, "brand": None, "product": "Vitamin C Retard 500"}, ["Cetebe", "VitaminCRetard500"])
    assert r.status == "not_ingredient"


def test_sharp_non_drink_marked_readable_is_not_ingredient():
    assert _build({**NON_DRINK, "readable": True}, []).status == "not_ingredient"


def test_blurry_photo_stays_unclear_with_barcode_offer():
    r = _build(BLURRY, [])
    assert r.status == "unclear" and r.suggestBarcode is True and r.item is None
    # A brand the model guessed but OCR did not see is not proof that the photo was readable.
    r = _build({**NON_DRINK, "brand": "Ursus", "product": None}, ["xx", "7"])
    assert r.status == "unclear" and r.suggestBarcode is True


def test_invented_flavour_style_is_dropped_and_price_is_not_a_volume():
    r = _build(CAPPY, ["PLINDEPULPA", "FRUCTELOR", "Cappy", "Pulpy", "Piersici", "105"])
    assert r.status == "recognized" and r.item.category == "juice"
    assert r.item.style is None  # "apple" is not on a peach label
    assert r.item.volumeMl is None  # "105" with no unit (shelf price 10.5) is not 1050 ml
    r = _build({**CAPPY, "volumeMl": 1050}, ["Cappy", "Piersici", "10.5"])
    assert r.item.volumeMl is None


def test_style_from_the_label_is_kept():
    ocr = ["Cappy", "Pulpy", "Piersici"]
    assert _build({**CAPPY, "style": "Suc de piersici cu pulpă"}, ocr).item.style == "Suc de piersici cu pulpă"
    assert _build({**CAPPY, "style": "peach juice with pulp"}, ocr).item.style == "peach juice with pulp"
    assert _build({**CAPPY, "style": "Portocale"}, ["Cappy.", "Pulpy", "ortocale"]).item.style == "Portocale"
    assert _build({**CAPPY, "style": "Lemonade", "category": "soda_mixer"}, ["Cappy.", "Lemonode"]).item.style == "Lemonade"
    assert _build({**GOOD, "style": "London dry gin"}, []).item.style == "London dry gin"


def test_volume_plausibility():
    from app.pipeline import plausible_volume
    assert plausible_volume(700, ["Bombay", "70 cl"]) == 700  # OCR with a unit wins
    assert plausible_volume(330, ["Ursus", "0,5 L"]) == 500
    assert plausible_volume(500, ["0,5", "L"]) == 500  # unit on the next OCR line: not a bare number
    assert plausible_volume(250, []) == 250
    assert plausible_volume(105, ["Cappy", "105"]) is None  # a bare price taken as is
    assert plausible_volume(5000, []) is None and plausible_volume(10, []) is None  # outside 20-3000 ml
    assert plausible_volume(1050, ["Cappy", "105"]) is None
    assert plausible_volume(1050, ["10,5 lei"]) is None
    assert plausible_volume(True, []) is None


def test_milk_carton_with_contradictory_flag_is_dairy_but_tinned_produce_is_refused():
    milk = {**CAPPY, "isDrinkIngredient": False, "category": "dairy_cream", "brand": "ZUZU", "product": "lapte",
            "style": None, "volumeMl": None}
    r = _build(milk, ["ZUZU", "lapte", "3,5%grasime"])
    assert r.status == "recognized" and r.item.category == "dairy_cream" and r.item.isAlcoholic is False
    assert _build({**milk, "confidence": 0.3}, []).status == "not_ingredient"  # unsure: the flag stands
    beet = {**milk, "category": "fresh_fruit", "brand": "Freshona", "product": "Buraczki"}
    assert _build(beet, ["Freshona"]).status == "not_ingredient"
    oil = {**milk, "brand": "Costa d'Oro", "product": "Extra Vergine"}
    assert _build(oil, ["Costa d'Oro", "Extra Vergine"]).status == "not_ingredient"  # no dairy word on the label
