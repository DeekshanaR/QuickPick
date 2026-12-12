# WhatsOrder: chat-to-order automation for small shops

Demo store: **QuickPick** (28 groceries). The bot first asks the customer to pick **English, Hindi or Tamil** and then replies only in that language; replies never mix languages.

Customers send a messy grocery list in chat. WhatsOrder parses it, matches real catalog items, holds stock, issues an invoice, takes payment through a webhook, and tracks delivery. The owner gets a live dashboard.

**Live demo:** enable GitHub Pages (Settings > Pages > `main` / `/docs`) and open the URL.

## Flow
```
chat message -> parse (qty, unit, item, slot) -> fuzzy catalog match -> stock check + 15-min hold
   -> summary -> CONFIRM -> invoice + pay link -> payment webhook (idempotent)
   -> stock deducted -> packed -> out for delivery -> delivered -> owner dashboard
```

## What it handles
- Typos ("tomatto"), Hindi and Tamil script input ("2 किलो टमाटर", "அரை டஜன் முட்டை"), "half dozen", "500g" to 0.5 kg
- Partial stock and out-of-stock items, with the rest of the order still going through
- Stock reservation with a timeout; cancel and edit release stock
- Duplicate payment webhooks are ignored; late payments re-take stock or flag a refund
- Never invents products: unmatched words are reported back

## The conversation is a flow
1. **Language** - English by default; the customer can type `language` (or tap the globe on the demo) to switch to Hindi or Tamil.
2. **Items** - add, remove, right-size; say DONE when finished.
3. **Delivery time** - express (ETA 12 to 30 min) or a one-hour slot.
4. **Address** - saved fictional addresses; unserviceable pincodes are refused.
5. **Confirm or cancel** - then payment, a named delivery partner, and the bill.
`back` returns to editing the cart; `cancel` works at any step. The suggestion buttons change with the step, so only a few are shown at a time.

## Regional service areas
The language decides the region, so the saved addresses, own-address example, delivery range, ETA, bill and hub all match it:

| Language | Region | Pincodes served | Example |
|---|---|---|---|
| English | Greenfield (fictional) | 999100 to 999499 | Flat 5, Lake View Road, 999250 |
| Hindi | Delhi | 110001 to 110096 | फ्लैट 5, सेक्टर 7, रोहिणी, 110085 |
| Tamil | Coimbatore | 641001 to 641050 | ஃபிளாட் 5, ஆர்.எஸ். புரம், 641002 |

A pincode from another region (for example 999250 in a Tamil chat) is politely refused. The regions live in `whatsorder/data.json` under `regions`, so adding a city is a data change.

## Own address
In the address step the customer can pick **Other** and type any address ending in a 6-digit pincode. Pincodes 999100 to 999499 are served (distance is derived from the pincode), anything else is politely refused.

## Shop owner view
`Shop.history()` and `Shop.owner_summary()` give the owner every order (customer, items, address, time, partner, status, total) plus counts, revenue, average order and top sellers. They are exposed at `GET /owner/orders` and `GET /owner/summary`, protected by an `x-owner-token` header that must match the `OWNER_TOKEN` environment variable (no token set means nobody gets in). The demo page has a **Shop owner view** tab with the same data, an order history table with filters, a detail view with timeline and bill, and stock levels.

## Bill and brand
The demo's **Download bill (PDF)** button builds a PDF in the browser (jsPDF) and hands it to the viewer to save; when the page is hosted normally it falls back to the browser's print dialog. `whatsorder/receipt.py` renders a printable bill (also served at `/receipt/{order_id}`) with a thank-you note and the round shop seal. The logo and seal are inline SVGs in `whatsorder/brand.py` (also saved as `docs/logo.svg` and `docs/seal.svg`). Fonts: Bricolage Grotesque and Fredoka for headings, Urbanist for text.

## Freshness Clock (the unusual part)
Tell the bot how many people you are feeding (`household 4`). For every item it compares how long the item stays fresh with how fast that household uses it. If you order 6 kg of tomatoes for four people, it warns you, and `right-size` trims the cart to what will actually be eaten and shows the rupees saved. A use-first timeline ranks items by shelf life. Shelf-life and consumption figures are rough planning estimates in `data.json`, not food-safety advice.

## Cart conversation
Items accumulate: `1 kg apple` then `add garlic` gives both. Repeats merge, `remove garlic` drops one, unavailable items are named and the cart is re-listed. The example hint appears only in the first greeting.

## Addresses, ETA and time slots
Customers choose from saved addresses (all fictional, pincodes 9991xx to 9999xx). Each serviceable pincode has a distance, and the express ETA is `8 min + 3 min/km + 2 min per active order`, capped at 30 minutes. A pincode outside the service area (999990) is refused at confirmation. The time can be express (now) or a one-hour window (`reschedule tomorrow 8 am`, also in Hindi/Tamil), changeable until the order is out for delivery.

## Delivery stages
After payment: packed, then a delivery partner (English first name) is assigned and the customer gets a live countdown, then delivered. "Delivered" is only sent after the ETA runs out. The demo runs a simulated clock; speed (1x/30x/120x) and "Skip to next stage" make it easy to fast-forward.

## Who sees what
- **Customer:** only the chat (WhatsApp), the payment page, and optionally a tracking link with the ETA and partner.
- **Shop owner:** a separate, login-protected dashboard with stock and sales.
- The demo page shows both sides together so interviewers can see everything; panels are tagged "Customer sees this" or "Shop owner only".

## Live payments (Razorpay)
`whatsorder/payments.py` creates a hosted payment link per order and verifies webhooks with HMAC-SHA256. Use Razorpay **test mode** first (no real money).
```bash
export RAZORPAY_KEY_ID=rzp_test_xxx RAZORPAY_KEY_SECRET=xxx RAZORPAY_WEBHOOK_SECRET=xxx
uvicorn whatsorder.main:app
```
Point a Razorpay webhook (event `payment_link.paid`) at `https://<your-host>/razorpay-webhook`. Signature checking and event parsing are unit-tested; the calls to Razorpay itself are untested until you run them with your keys, so check them against Razorpay's current docs.

## Run
```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -q                              # 36 tests
uvicorn whatsorder.main:app --reload   # API docs at http://localhost:8000/docs
```
```bash
curl -X POST localhost:8000/webhook -H 'content-type: application/json' \
  -d '{"phone":"91999","text":"2 kg tomato, 1 dozen eggs tomorrow evening"}'
```
Docker: `docker build -t whatsorder . && docker run -p 8000:8000 whatsorder`

## Structure
| Path | Purpose |
|---|---|
| `whatsorder/data.json` | catalog, units, words and all messages in 3 languages (single source of truth) |
| `build_demo.py` | rebuilds `docs/index.html` from `docs/index.src.html` + data.json |
| `whatsorder/core.py` | parsing, matching, inventory holds, order state machine, payments |
| `whatsorder/main.py` | FastAPI endpoints `/webhook`, `/payment-webhook`, `/dashboard` |
| `tests/` | pytest suite with a fake clock for expiry tests |
| `docs/index.html` | interactive demo (JS port of core logic) |

## Honest scope and roadmap
The parser is rule-based, the payment is mocked, and state is in memory. Planned: LLM structured-output parser for harder messages, WhatsApp Cloud API connector, Razorpay with signature verification, PostgreSQL, voice notes via Whisper, and an evaluation set of 100 messy orders with accuracy reporting.

## Resume bullets
- Built a chat-to-order automation (Python/FastAPI) covering parsing, fuzzy catalog matching, stock reservation, idempotent payment webhooks and delivery tracking.
- Wrote 36 automated tests, including expiry, duplicate-webhook and late-payment edge cases, and shipped an interactive trilingual (English/Hindi/Tamil) demo.
