import re
import pytest
from whatsorder.core import CATALOG, Shop, match, parse_chunk, parse_slot, convert, status_message, summary
from whatsorder.receipt import render_receipt

MSG = "2 kg tomato, 1 dozen eggs and 500g paneer"


def make():
    t = {"now": 0}
    return Shop(clock=lambda: t["now"]), t  # English is the default language


def place(s, phone, text=MSG, slot="now", addr="1"):
    """Runs the whole flow: items -> done -> time -> address -> confirm."""
    for msg in (text, "done", slot, addr, "confirm"):
        s.handle(phone, msg)
    return s.sessions[phone]["order"]


def items(s, phone):
    return {i["sku"]: i["qty"] for i in s.sessions[phone]["order"]["items"]}


def test_catalog_is_large():
    assert len(CATALOG) >= 25 and all(c["names"]["hi"] and c["names"]["ta"] for c in CATALOG)


def test_parse_variants():
    assert parse_chunk("2 kg of tomato") == {"name": "tomato", "qty": 2.0, "unit": "kg"}
    assert parse_chunk("half dozen eggs") == {"name": "eggs", "qty": 0.5, "unit": "dozen"}
    assert parse_chunk("paneer 500g") == {"name": "paneer", "qty": 500.0, "unit": "g"}
    assert parse_chunk("2 किलो टमाटर") == {"name": "टमाटर", "qty": 2.0, "unit": "kg"}
    assert parse_chunk("அரை டஜன் முட்டை") == {"name": "முட்டை", "qty": 0.5, "unit": "dozen"}
    assert parse_chunk("milk")["qty"] == 1.0 and parse_chunk("please") is None


def test_fuzzy_and_native_names():
    assert match("tomatto")[0]["sku"] == "TOM"
    assert match("टमाटर")[0]["sku"] == "TOM" and match("தக்காளி")[0]["sku"] == "TOM"
    assert match("laptop")[0] is None  # never invents products


def test_unit_conversion():
    assert convert(500, "g", "kg") == 0.5 and convert(250, "ml", "l") == 0.25
    assert convert(1, "dozen", "kg") is None


def test_slot():
    assert parse_slot("tomorrow 8 am") == ("tomorrow", 8) and parse_slot("today 6pm") == ("today", 18)
    assert parse_slot("कल शाम") == ("tomorrow", 18) and parse_slot("express") == "now" and parse_slot("eggs") == "now"
    assert parse_slot("tomorrow morning", ("today", 10)) == ("tomorrow", 9)


def test_english_is_the_default_and_language_can_still_be_switched():
    s = Shop()
    assert "DONE" in s.handle("x", "2 kg tomato")  # straight to the order, no language question
    assert "1. English" in s.handle("x", "language") and "हिन्दी में" in s.handle("x", "hindi")
    assert "कुल" in s.handle("x", "2 किलो टमाटर")


def test_flow_runs_in_order():
    s, _ = make()
    assert "cart is empty" in s.handle("91", "done")  # cannot skip ahead with no items
    assert "DONE" in s.handle("91", MSG) and "for example" not in s.handle("91", "add garlic")
    assert "When would you like" in s.handle("91", "done")  # step 2: timing
    assert "When would you like" in s.handle("91", "banana")  # not a time: asks again, adds nothing
    r = s.handle("91", "tomorrow evening")  # step 3: address
    assert "Tomorrow, 6 PM - 7 PM" in r and "Choose an address" in r
    assert "Choose an address" in s.handle("91", "banana")
    r = s.handle("91", "weekend")
    assert "don't deliver to 999990" in r and s.sessions["91"]["state"] == "address"
    r = s.handle("91", "2")  # step 4: review, confirm or cancel
    assert "Riverside" in r and "CONFIRM" in r and "CANCEL" in r and s.sessions["91"]["state"] == "review"
    assert "INVOICE" in s.handle("91", "confirm")


def test_place_and_time_appear_only_in_the_final_review():
    s, _ = make()
    r = s.handle("1", "1 kg apple")
    assert "Total" in r and "Deliver to" not in r and "Delivery:" not in r  # still choosing items
    s.handle("1", "done"); s.handle("1", "now")
    r = s.handle("1", "1")
    assert "Deliver to: Home, Maple Heights 999101" in r and "Delivery: Express" in r and "CONFIRM" in r


def test_back_returns_to_editing_and_cancel_works_anywhere():
    s, _ = make()
    s.handle("1", "1 kg apple"); s.handle("1", "done")
    assert "Your cart so far" in s.handle("1", "back") and s.sessions["1"]["state"] == "ordering"
    s.handle("1", "done"); s.handle("1", "now")
    assert "cancelled" in s.handle("1", "cancel") and s.res["APP"] == 0 and s.sessions["1"]["state"] == "new"


def test_replies_follow_chosen_language_without_mixing():
    s, _ = make()
    en = s.handle("91", MSG) + s.handle("91", "done") + s.handle("91", "now") + s.handle("91", "1")
    assert not re.search(r"[\u0900-\u0DFF]", en)  # no Hindi/Tamil leaks into English
    s.handle("h", "language"); s.handle("h", "hindi")
    hi = s.handle("h", "2 किलो टमाटर और आधा दर्जन अंडे")
    assert "कुल" in hi and "₹122" in hi and not re.search(r"[\u0B80-\u0BFF]", hi)
    s.handle("t", "language"); s.handle("t", "3")
    ta = s.handle("t", "2 கிலோ தக்காளி, அரை டஜன் முட்டை")
    assert "மொத்தம்" in ta and "₹122" in ta and not re.search(r"[\u0900-\u097F]", ta)
    assert s.res["TOM"] == 6  # three customers each hold 2 kg


def test_full_happy_path():
    s, _ = make()
    o = place(s, "91", MSG, "tomorrow evening")
    assert o["slot"] == ("tomorrow", 18) and o["total"] == 354 and s.res["PAN"] == 0.5
    assert s.pay(o["id"], "evt1") == "paid"
    assert s.p["PAN"]["stock"] == 2.5 and s.res["PAN"] == 0
    assert [s.advance(o["id"]) for _ in range(3)] == ["packed", "out_for_delivery", "delivered"]
    d = s.dashboard()
    assert d["orders"] == 1 and d["revenue"] == 354


def test_partial_and_out_of_stock():
    s, _ = make()
    s.handle("1", "5 kg paneer")
    o = s.sessions["1"]["order"]
    assert o["items"][0]["qty"] == 3 and o["items"][0]["short"]
    assert "not available right now: Paneer" in s.handle("2", "1 kg paneer, 1 kg rice")


def test_cart_builds_up_across_messages():
    s, _ = make()
    s.handle("1", "1 kg apple"); r = s.handle("1", "add garlic")
    assert set(items(s, "1")) == {"APP", "GAR"} and "Apple" in r and "Garlic" in r
    s.handle("1", "add 2 kg apple")
    assert items(s, "1")["APP"] == 3 and s.res["APP"] == 3


def test_unavailable_item_is_reported_and_cart_reorganised():
    s, _ = make()
    s.handle("1", "1 kg apple"); s.handle("2", "3 kg paneer")
    r = s.handle("1", "add 1 kg paneer, 1 kg onion")
    assert "not available right now: Paneer" in r and "Apple" in r and "Onion" in r and "updated cart" in r
    assert set(items(s, "1")) == {"APP", "ONI"}


def test_remove_item():
    s, _ = make()
    s.handle("1", "1 kg apple, 1 kg garlic")
    assert "Removed: Garlic" in s.handle("1", "remove garlic") and set(items(s, "1")) == {"APP"} and s.res["GAR"] == 0
    assert "Not in your cart: ginger" in s.handle("1", "remove ginger")


def test_freshness_clock_and_rightsize():
    s, _ = make()
    assert "RIGHT-SIZE" in s.handle("1", "6 kg tomato")
    r = s.handle("1", "right-size")
    assert items(s, "1")["TOM"] == 2.5 and s.res["TOM"] == 2.5 and "save ₹140" in r
    assert "Nothing to trim" in s.handle("1", "right-size")


def test_household_size_changes_the_advice():
    s, _ = make()
    assert "8 people" in s.handle("1", "household 8")
    assert "RIGHT-SIZE" not in s.handle("1", "6 kg tomato")


def test_cancel_and_hold_expiry_release_stock():
    s, t = make()
    s.handle("1", "2 kg tomato"); s.handle("1", "cancel")
    assert s.res["TOM"] == 0
    s.handle("1", "3 kg paneer")
    t["now"] = 1000
    assert "not available" not in s.handle("2", "3 kg paneer")
    assert "hold ended" in s.handle("1", "done")


def test_payment_webhook_is_idempotent():
    s, _ = make()
    o = place(s, "1")
    assert s.pay(o["id"], "e1") == "paid" and s.pay(o["id"], "e1") == "duplicate"
    assert s.revenue == 354 and s.p["PAN"]["stock"] == 2.5


def test_late_payment_refund_or_retake():
    s, t = make()
    o = place(s, "1", "1 kg paneer")
    t["now"] = 1000
    s.handle("2", "3 kg paneer")  # someone else grabs the stock
    assert s.pay(o["id"], "e1") == "refund_due"
    s2, t2 = make()
    o2 = place(s2, "1", "1 kg paneer")
    t2["now"] = 1000
    assert s2.pay(o2["id"], "e2") == "paid"


def test_delivery_stages_and_rider():
    s, _ = make()
    o = place(s, "1"); s.pay(o["id"], "e")
    assert "packing" in status_message(o, "en") and "Thank you for shopping" in status_message(o, "en") and "rider" not in o
    assert s.advance(o["id"]) == "packed" and "packed" in status_message(o, "en")
    assert s.advance(o["id"]) == "out_for_delivery"
    assert "Daniel is on the way" in status_message(o, "en") and "Daniel" in status_message(o, "hi") and f"{o['eta']} min" in status_message(o, "en")
    assert s.advance(o["id"]) == "delivered" and s.advance(o["id"]) == "delivered"


def test_eta_by_pincode_is_capped_at_30():
    s, _ = make()
    assert s.eta("999101") == 12 and s.eta("999204") == 20 and s.eta("999307") == 25
    assert s.eta("999412") == 30 and s.eta("999990") is None
    o = place(s, "1"); assert s.eta("999101") == 12  # unpaid orders add no load
    s.pay(o["id"], "e"); assert s.eta("999101") == 14


def test_address_commands():
    s, _ = make()
    assert "1. Home" in s.handle("1", "address") and "5. Weekend house" in s.handle("1", "address")
    s.handle("1", "1 kg apple")
    r = s.handle("1", "address work")
    assert "Riverside" in r and "999204" in r and "20 min" in r
    assert "Block C" in s.handle("1", "deliver to 2")
    assert "don't deliver to 999990" in s.handle("1", "address weekend") and s.sessions["1"]["addr"] == "work"


def test_reschedule_until_out_for_delivery():
    s, _ = make()
    o = place(s, "1")
    assert "Tomorrow, 8 AM - 9 AM" in s.handle("1", "reschedule tomorrow 8 am") and o["slot"] == ("tomorrow", 8)
    assert "Which time" in s.handle("1", "reschedule")
    s.pay(o["id"], "e"); s.advance(o["id"])
    assert "Express" in s.handle("1", "change time now") and o["slot"] == "now"
    s.advance(o["id"])
    assert "on its way" in s.handle("1", "reschedule tomorrow 8 am") and o["slot"] == "now"
    s.advance(o["id"])
    assert "don't have an order" in s.handle("1", "reschedule tomorrow 8 am")


def test_reschedule_in_hindi():
    s, _ = make()
    s.handle("h", "language"); s.handle("h", "hindi"); s.handle("h", "1 किलो सेब")
    assert "कल, 9 AM - 10 AM" in s.handle("h", "समय बदलें कल सुबह")


def test_own_address_with_pincode():
    s, _ = make()
    s.handle("1", "1 kg apple"); s.handle("1", "done"); s.handle("1", "now")
    assert "6. Other" in s.handle("1", "banana")  # the list offers an 'Other' option
    assert "6-digit pincode" in s.handle("1", "other") and s.sessions["1"]["state"] == "custom_addr"
    assert "6-digit pincode" in s.handle("1", "Flat 5, Lake View Road")  # no pincode: asks again
    assert "don't deliver to 999777" in s.handle("1", "Flat 5, Lake View Road, 999777") and s.sessions["1"]["state"] == "custom_addr"
    r = s.handle("1", "Flat 5, Lake View Road, 999250")
    assert "Flat 5, Lake View Road" in r and "Other" in r and "11 min" in r and "CONFIRM" in r and s.sessions["1"]["state"] == "review"
    o = s.sessions["1"]["order"]
    assert "INVOICE" in s.handle("1", "confirm") and o["addr_obj"]["pin"] == "999250"
    s.pay(o["id"], "e")
    assert "Flat 5, Lake View Road" in render_receipt(o, "en")


def test_service_area_pincodes():
    s, _ = make()
    assert s.eta("999250") == 11 and s.eta("999499") is not None and s.eta("999500") is None and s.eta("999099") is None


def test_owner_history_and_summary():
    s, _ = make()
    a = place(s, "1"); s.pay(a["id"], "e1"); [s.advance(a["id"]) for _ in range(3)]
    s.handle("2", "2 kg onion"); s.handle("2", "cancel")
    b = place(s, "91", "1 kg apple"); s.pay(b["id"], "e2")
    sm = s.owner_summary()
    assert sm["orders_placed"] == 3 and sm["paid"] == 2 and sm["delivered"] == 1 and sm["cancelled_or_expired"] == 1
    assert sm["revenue"] == 354 + 180 and sm["avg_order"] == 267 and sm["top_items"][0][0] == "Paneer"
    h = s.history()
    assert len(h) == 3 and {r["status"] for r in h} == {"delivered", "cancelled", "paid"}
    r = next(x for x in h if x["id"] == a["id"])
    assert r["phone"] == "1" and r["items"][0]["name"] == "Tomato" and "Maple Heights" in r["address"] and r["rider"] == "Daniel"


def test_each_language_has_its_own_service_region():
    s, _ = make()
    assert s.eta("999250") == 11 and s.eta("999250", "ta") is None and s.eta("999250", "hi") is None
    assert s.eta("641002", "ta") == 12 and s.eta("641050", "ta") is not None and s.eta("641051", "ta") is None
    assert s.eta("110085", "hi") == 12 and s.eta("110096", "hi") == 11 and s.eta("110097", "hi") is None and s.eta("643001", "ta") is None


def test_tamil_customer_gets_coimbatore_pincodes():
    s, _ = make()
    s.handle("t", "language"); s.handle("t", "tamil")
    s.handle("t", "2 கிலோ தக்காளி"); s.handle("t", "done")
    lst = s.handle("t", "now")
    assert "ஆர்.எஸ். புரம் 641002" in lst and "999" not in lst
    ask = s.handle("t", "other")
    assert "641001" in ask and "641050" in ask and "ஃபிளாட் 5, ஆர்.எஸ். புரம், 641002" in ask and "999" not in ask
    assert "999250" in s.handle("t", "Flat 5, Lake View Road, 999250") and s.sessions["t"]["state"] == "custom_addr"  # English pincode refused
    r = s.handle("t", "ஃபிளாட் 5, ஆர்.எஸ். புரம், 641002")
    assert s.sessions["t"]["state"] == "review" and "641002" in r
    o = s.sessions["t"]["order"]; s.handle("t", "ஆம்"); s.pay(o["id"], "e")
    assert "கோயம்புத்தூர்" in render_receipt(o, "ta") and "999" not in render_receipt(o, "ta")


def test_hindi_customer_gets_delhi_pincodes():
    s, _ = make()
    s.handle("h", "language"); s.handle("h", "hindi")
    s.handle("h", "1 किलो सेब"); s.handle("h", "done"); lst = s.handle("h", "now")
    assert "रोहिणी 110085" in lst and "999" not in lst
    ask = s.handle("h", "other")
    assert "110001" in ask and "110096" in ask and "फ्लैट 5, सेक्टर 7, रोहिणी, 110085" in ask
    r = s.handle("h", "फ्लैट 5, सेक्टर 7, रोहिणी, 110085")
    assert s.sessions["h"]["state"] == "review" and "110085" in r
    assert "121001" in s.handle("h", "address weekend")  # Faridabad is outside the service area


def test_switching_language_resets_the_address_to_the_new_region():
    s, _ = make()
    s.handle("1", "1 kg apple"); s.handle("1", "done"); s.handle("1", "now"); s.handle("1", "other")
    s.handle("1", "Flat 5, Lake View Road, 999250")
    s.handle("1", "language"); s.handle("1", "tamil")
    assert s.sessions["1"]["addr"] == "home" and s.sessions["1"]["custom"] is None


def test_receipt_has_thanks_and_seal():
    s, _ = make()
    o = place(s, "1"); s.pay(o["id"], "e")
    html = render_receipt(o, "en")
    assert "Thank you for shopping with QuickPick!" in html and "OFFICIAL SEAL" in html and "₹354" in html
    assert "<svg" in html and o["id"] in html and "QuickPick Hub" in html and "Paneer" in html
    assert "धन्यवाद" in render_receipt(o, "hi") and "நன்றி" in render_receipt(o, "ta")


def test_razorpay_signature_and_event():
    import hashlib, hmac
    from whatsorder.payments import paid_order_id, verify_signature
    body = b'{"event":"payment_link.paid"}'
    sig = hmac.new(b"sec", body, hashlib.sha256).hexdigest()
    assert verify_signature(body, sig, "sec") and not verify_signature(body + b"x", sig, "sec") and not verify_signature(body, sig, "")
    ev = {"event": "payment_link.paid", "payload": {"payment_link": {"entity": {"reference_id": "WO1"}}}}
    assert paid_order_id(ev) == "WO1" and paid_order_id({"event": "other"}) is None


def test_first_message_that_is_not_an_order_gets_a_welcome():
    s = Shop()
    r = s.handle("x", "hello there")
    assert "Welcome to QuickPick" in r and "for example" in r
    assert "couldn't find" in s.handle("x", "hello there")


def test_api():
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from whatsorder.main import app
    c = TestClient(app)
    assert "DONE" in c.post("/webhook", json={"phone": "9", "text": "1 kg rice"}).json()["reply"]
    assert "1. English" in c.post("/webhook", json={"phone": "9", "text": "language"}).json()["reply"]
    assert c.get("/dashboard").json()["orders"] == 0
    assert c.post("/razorpay-webhook", content=b"{}", headers={"x-razorpay-signature": "bad"}).status_code == 400
    assert c.get("/receipt/NOPE").status_code == 404
    assert c.get("/owner/summary").status_code == 403  # owner data is never public
    import os
    os.environ["OWNER_TOKEN"] = "t0k"
    try:
        assert c.get("/owner/summary", headers={"x-owner-token": "t0k"}).json()["orders_placed"] >= 0
        assert c.get("/owner/orders", headers={"x-owner-token": "wrong"}).status_code == 403
    finally:
        del os.environ["OWNER_TOKEN"]
