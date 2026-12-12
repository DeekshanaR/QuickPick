"""Live payments via Razorpay (test or live keys). Needs RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET."""
import base64, hashlib, hmac, json, os, urllib.request


def live():
    return bool(os.getenv("RAZORPAY_KEY_ID") and os.getenv("RAZORPAY_KEY_SECRET"))


def create_payment_link(order):
    """Creates a UPI-capable hosted payment link for an order and returns its short URL."""
    auth = base64.b64encode(f"{os.environ['RAZORPAY_KEY_ID']}:{os.environ['RAZORPAY_KEY_SECRET']}".encode()).decode()
    body = {"amount": int(round(order["total"] * 100)), "currency": "INR", "reference_id": order["id"],
            "description": f"QuickPick order {order['id']}", "notify": {"sms": False, "email": False}}
    req = urllib.request.Request("https://api.razorpay.com/v1/payment_links", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)["short_url"]


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    """Webhook authenticity check: HMAC-SHA256 of the raw body with the webhook secret."""
    if not secret:
        return False
    return hmac.compare_digest(hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), signature or "")


def paid_order_id(payload: dict):
    if payload.get("event") != "payment_link.paid":
        return None
    return payload["payload"]["payment_link"]["entity"].get("reference_id")
