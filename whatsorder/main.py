"""HTTP layer. Run: uvicorn whatsorder.main:app --reload  (docs at /docs)"""
import json, os
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from .core import D, FLOW, Shop
from .receipt import render_receipt
from .payments import create_payment_link, live, paid_order_id, verify_signature

app, shop = FastAPI(title="QuickPick"), Shop()


class Msg(BaseModel):
    phone: str
    text: str


@app.post("/webhook")
def webhook(m: Msg):
    reply = shop.handle(m.phone, m.text)
    o = shop.sessions[m.phone]["order"]
    if o and o["status"] == "awaiting_payment" and live():
        if "pay_url" not in o:
            try:
                o["pay_url"] = create_payment_link(o)
            except Exception:  # keep the placeholder link; check keys and logs
                pass
        if "pay_url" in o:
            reply = reply.replace(f"https://pay.example/{o['id']}", o["pay_url"])
    return {"reply": reply}


@app.post("/razorpay-webhook")
async def razorpay_webhook(req: Request):
    body = await req.body()
    if not verify_signature(body, req.headers.get("x-razorpay-signature", ""), os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")):
        raise HTTPException(400, "bad signature")
    oid = paid_order_id(json.loads(body))
    if not oid:
        return {"result": "ignored"}
    return {"result": shop.pay(oid, req.headers.get("x-razorpay-event-id", oid))}


@app.get("/dashboard")
def dashboard():
    return shop.dashboard()


@app.get("/receipt/{order_id}", response_class=HTMLResponse)
def receipt(order_id: str, lang: str = "en"):
    o = shop.orders.get(order_id)
    if not o or o["status"] not in FLOW:
        raise HTTPException(404, "no paid order with that id")
    return render_receipt(o, lang if lang in D["msg"] else "en")


def _owner_only(token):
    if not os.environ.get("OWNER_TOKEN") or token != os.environ["OWNER_TOKEN"]:
        raise HTTPException(403, "shop owner only")


@app.get("/owner/summary")
def owner_summary(x_owner_token: str = Header("")):
    _owner_only(x_owner_token)
    return shop.owner_summary()


@app.get("/owner/orders")
def owner_orders(x_owner_token: str = Header("")):
    _owner_only(x_owner_token)
    return shop.history()
