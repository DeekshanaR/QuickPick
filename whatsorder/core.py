"""WhatsOrder core: language choice, order parsing, catalog matching, stock holds, payments."""
import json, math, pathlib, re, time, uuid

D = json.loads((pathlib.Path(__file__).parent / "data.json").read_text(encoding="utf-8"))
SHOP = D["shop"]
ASK = D["ask_lang"].format(shop=SHOP)
CATALOG = [{"sku": r[0], "names": {"en": r[1], "hi": r[2], "ta": r[3]}, "unit": r[4], "price": r[5],
            "stock": r[6], "aliases": sorted({r[1].lower(), r[2], r[3], *r[7]})} for r in D["catalog"]]
BY_SKU = {c["sku"]: c for c in CATALOG}


def _rev(d):
    return {a: k for k, al in d.items() for a in al}


UNITS, SLOTW = _rev(D["units"]), _rev(D["slots"])
WORDS = {a: float(n) for n, al in D["words"].items() for a in al}
STOP = set(D["stop"]) | set(SLOTW)
FRESH, CMD = D["fresh"], D["cmd"]
REMOVE, PEOPLE_W = CMD["remove"], set(CMD["people"])
STEP = {"kg": 0.5, "l": 0.5, "dozen": 0.5, "pc": 1}
TIME = re.compile(r"\b(\d{1,2})\s*(am|pm)\b")
NOWW, PART_H = set(CMD["now"]), {"morning": 9, "afternoon": 14, "evening": 18}
REG = {lg: {"city": r["city"], "hub": r["hub"], "range": tuple(r["range"]), "zones": r["zones"], "example": r["example"],
            "addr": {a[0]: {"id": a[0], "names": {"en": a[1], "hi": a[2], "ta": a[3]}, "line": a[4], "area": a[5], "pin": a[6], "city": r["city"]}
                     for a in r["addresses"]}} for lg, r in D["regions"].items()}  # each language has its own service region
ADDR = REG["en"]["addr"]
FLOW = ["paid", "packed", "out_for_delivery", "delivered"]
TOK = re.compile(r"\d+(?:\.\d+)?|[^\d\s,.;:!?+]+")  # works for Latin, Devanagari and Tamil
SPLIT = re.compile(r",|\band\b|\n|\+| और | மற்றும் ")


def _num(t):
    return float(t) if t[0].isdigit() else WORDS.get(t)


def parse_chunk(chunk):
    """'2 kg tomato' / 'paneer 500g' / '2 किलो टमाटर' -> {name, qty, unit}"""
    t = [x for x in TOK.findall(chunk.lower()) if x not in STOP]
    if not t:
        return None
    qty = unit = None
    if _num(t[0]) is not None:
        qty = _num(t[0]); t = t[1:]
        if t and t[0] in UNITS:
            unit = UNITS[t[0]]; t = t[1:]
    else:
        i = next((k for k, x in enumerate(t) if x[0].isdigit()), 0)
        if i > 0:
            qty = _num(t[i])
            if i + 1 < len(t) and t[i + 1] in UNITS:
                unit = UNITS[t[i + 1]]
            t = t[:i]
    return {"name": " ".join(t), "qty": 1.0 if qty is None else qty, "unit": unit} if t else None


OTHER, CUSTOM_NAMES, PIN = {"id": "other"}, {"en": "Other", "hi": "अन्य", "ta": "மற்றவை"}, re.compile(r"\b(\d{6})\b")


def km_for(pin, lang="en"):
    """Distance from the regional hub. Known pincodes have a fixed value; other pincodes in the region's range get 1-7 km."""
    r = REG[lang]
    if pin in r["zones"]:
        return r["zones"][pin]
    return 1.0 + int(pin) % 7 if r["range"][0] <= int(pin) <= r["range"][1] else None


def addr_of(o):
    return o.get("addr_obj") or ADDR[o.get("addr", "home")]


def addr_short(a, lang):
    return ", ".join(x for x in (a["names"][lang], a["area"]) if x) + " " + a["pin"]


def parse_slot(text, prev="now"):
    """'now' (express) or (day, hour) for a one-hour window, e.g. ('tomorrow', 8) = tomorrow 8-9 AM."""
    low = text.lower(); toks = TOK.findall(low); ks = {SLOTW[w] for w in toks if w in SLOTW}
    if any(w in NOWW for w in toks):
        return "now"
    mt = TIME.search(low)
    hour = int(mt[1]) % 12 + (12 if mt[2] == "pm" else 0) if mt else next((PART_H[p] for p in ("morning", "afternoon", "evening") if p in ks), None)
    if hour is None and not ks & {"today", "tomorrow"}:
        return prev
    if hour is None:
        hour = prev[1] if isinstance(prev, tuple) else 18
    return ("tomorrow" if "tomorrow" in ks else "today", min(21, max(8, hour)))


def has_slot(t):
    return bool(TIME.search(t)) or any(w in SLOTW or w in NOWW for w in TOK.findall(t))


def _h(h):
    return f"{(h - 1) % 12 + 1} {'AM' if h < 12 else 'PM'}"


def slot_text(slot, m, eta=0):
    if slot == "now":
        return m["express_in"].format(eta=eta)
    return f"{m[slot[0]]}, {_h(slot[1])} - {_h(slot[1] + 1)}"


def _pick_addr(t, lang="en"):
    saved = list(REG[lang]["addr"].values())
    if any(w in t for w in ("other", "अन्य", "மற்றவை")):
        return OTHER
    for tok in TOK.findall(t):
        if tok.isdigit() and 1 <= int(tok) <= len(saved) + 1:
            return OTHER if int(tok) == len(saved) + 1 else saved[int(tok) - 1]
    return next((a for a in saved if a["id"] in t or any(n.lower() in t for n in a["names"].values())), None)


def lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def match(name, catalog=CATALOG, cutoff=0.7):
    """Fuzzy-match a word to a real product (never invents products)."""
    best, score = None, 0.0
    for p in catalog:
        for a in p["aliases"]:
            s = 1 - lev(name, a) / max(len(name), len(a))
            if s > score:
                best, score = p, s
    return (best, score) if score >= cutoff else (None, score)


def convert(qty, unit, product_unit):
    if unit is None or unit == product_unit:
        return qty
    if (unit, product_unit) in (("g", "kg"), ("ml", "l")):
        return qty / 1000
    return None


def _q(n):
    return f"{n:g}"


def _name(sku, lang):
    return BY_SKU[sku]["names"][lang]


def freshness(o, people):
    """Per item: how long it stays fresh vs how fast `people` will use it. Sorted: use-first on top."""
    out = []
    for i in o["items"]:
        shelf, pp = FRESH[i["sku"]]
        need = people * pp
        cap = need * shelf
        out.append({"sku": i["sku"], "shelf": shelf, "days": round(i["qty"] / need, 1), "cap": cap,
                    "waste": round(max(0.0, i["qty"] - cap), 2), "risk": i["qty"] > cap * 1.25})
    return sorted(out, key=lambda x: x["shelf"])


def _retotal(o):
    o["total"] = round(sum(i["line"] for i in o["items"]), 2)


def summary(o, lang, people=4, final=False):
    m, a = D["msg"][lang], addr_of(o)
    lines = [f"• {_q(i['qty'])} {m[i['unit']]} {_name(i['sku'], lang)} - ₹{_q(i['line'])}" + (f" {m['partial']}" if i["short"] else "")
             for i in o["items"]]
    head = m["oos"].format(items=", ".join(_name(k, lang) for k in o["missing"])) if o["missing"] else m["order_h"]
    out = [head, *lines, f"{m['total']}: ₹{_q(o['total'])}"]
    if final:  # place and time are shown only once the customer has chosen them
        out += [f"{m['deliver_to']}: {addr_short(a, lang)}", f"{m['delivery']}: {slot_text(o['slot'], m, o.get('eta') or 0)}"]
        if o.get("eta") is None:
            out.append(m["addr_far"].format(pin=a["pin"]))
    if o["unknown"]:
        out.append(f"{m['unk']}: " + ", ".join(o["unknown"]))
    risky = [_name(f["sku"], lang) for f in freshness(o, people) if f["risk"]]
    if risky:
        out.append(m["fc_warn"].format(n=people, items=", ".join(risky)))
    return "\n".join(out + [m["ask_confirm"] if final else m["ask_more"]])


def status_message(o, lang):
    """What the customer is told at each delivery stage."""
    m = D["msg"][lang]
    if o["status"] == "packed":
        return m["packed_msg"].format(id=o["id"])
    if o["status"] == "out_for_delivery":
        return m["rider_msg"].format(rider=o["rider"], eta=o.get("eta") or 12)
    return m["delivered"] if o["status"] == "delivered" else m["paid"].format(id=o["id"])


def invoice(o, lang):
    m = D["msg"][lang]
    lines = [f"{_q(i['qty'])} {m[i['unit']]} {_name(i['sku'], lang)}  ₹{_q(i['line'])}" for i in o["items"]]
    return "\n".join([f"{m['invoice']} {o['id']}", *lines, f"{m['total']} ₹{_q(o['total'])}",
                      f"{m['pay_link']}: https://pay.example/{o['id']}", m["hold"]])


class Shop:
    def __init__(self, catalog=CATALOG, hold=900, clock=time.time):
        self.p = {x["sku"]: dict(x) for x in catalog}
        self.res = {k: 0.0 for k in self.p}
        self.hold, self.clock = hold, clock
        self.sessions, self.orders, self.events, self.revenue = {}, {}, set(), 0.0

    def avail(self, sku):
        return self.p[sku]["stock"] - self.res[sku]

    def _release(self, o):
        if o.get("held"):
            for i in o["items"]:
                self.res[i["sku"]] -= i["qty"]
            o["held"] = False

    def sweep(self):
        for o in self.orders.values():
            if o["status"] in ("awaiting_confirmation", "awaiting_payment") and self.clock() > o["expires"]:
                self._release(o); o["status"] = "expired"

    def _new(self, phone):
        return {"id": "WO" + uuid.uuid4().hex[:6].upper(), "phone": phone, "items": [], "missing": [], "unknown": [],
                "total": 0.0, "slot": "now", "addr": "home", "eta": None, "created": self.clock(), "status": "awaiting_confirmation", "held": True, "expires": 0}

    def eta(self, pin, lang="en"):
        """Express minutes: 8 min base + 3 per km + 2 per active order. Capped at 30. None if the pincode is not served."""
        km = km_for(pin, lang)
        if km is None:
            return None
        active = sum(1 for x in self.orders.values() if x["status"] in ("paid", "packed", "out_for_delivery"))
        return min(30, 8 + math.ceil(3 * km) + 2 * active)

    @staticmethod
    def _welcome_or_none(s, m):
        """First message that is not an order gets the welcome text; later ones get the 'not found' reply."""
        first, s["greeted"] = not s["greeted"], True
        return m["hello"] if first else m["none"]

    def _a(self, s):
        lg = s["lang"]
        if s["addr"] == "custom":
            return {"id": "custom", "names": CUSTOM_NAMES, "line": s["custom"]["line"], "area": "", "pin": s["custom"]["pin"], "city": REG[lg]["city"]}
        return REG[lg]["addr"][s["addr"]]

    def _stamp(self, o, s):
        a = self._a(s)
        o["addr"], o["addr_obj"], o["eta"] = s["addr"], a, self.eta(a["pin"], s["lang"])

    def _sum(self, o, s, final=False):
        self._stamp(o, s)
        return summary(o, s["lang"], s["people"], final)

    def _eta(self, s):
        return self.eta(self._a(s)["pin"], s["lang"]) or 0

    def _custom_ask(self, lang):
        r = REG[lang]
        return D["msg"][lang]["addr_custom_ask"].format(example=r["example"], lo=r["range"][0], hi=r["range"][1])

    def _addr_prompt(self, lang):
        m, saved = D["msg"][lang], REG[lang]["addr"].values()
        rows = [f"{i}. {x['names'][lang]} - {x['area']} {x['pin']}" for i, x in enumerate(saved, 1)]
        return m["addr_list"] + "\n" + "\n".join(rows + [f"{len(rows) + 1}. {m['addr_other']}"])

    def _time_prompt(self, s):
        return D["msg"][s["lang"]]["ask_time"].format(eta=self._eta(s) or 12)

    def _set_addr(self, s, o, a):
        lang = s["lang"]; m = D["msg"][lang]
        if a is OTHER:  # free-text address: ask for it and come back here afterwards
            s["prev"], s["state"] = s["state"], "custom_addr"
            return self._custom_ask(lang)
        e = self.eta(a["pin"], lang)
        if e is None:  # unserviceable: refuse and stay where we are
            return m["addr_far"].format(pin=a["pin"])
        s["addr"] = a["id"]
        if o:
            self._stamp(o, s)
        loc = ", ".join(x for x in (a["line"], a["area"], a["city"]) if x)
        head = m["addr_set"].format(label=a["names"][lang], loc=loc, pin=a["pin"])
        if s["state"] == "address":
            s["state"] = "review"
            return head + "\n" + self._sum(o, s, True)
        return head + "\n" + (self._sum(o, s, True) if s["state"] == "review" else m["express_in"].format(eta=e))

    def add(self, o, text):
        """Adds items to an open cart (merging repeats). Unavailable items are noted, never silently dropped."""
        o["missing"], o["unknown"] = [], []
        for c in SPLIT.split(TIME.sub(" ", text.lower())):
            r = parse_chunk(c)
            if not r:
                continue
            prod, _ = match(r["name"])
            q = convert(r["qty"], r["unit"], prod["unit"]) if prod else None
            if q is None:
                o["unknown"].append(r["name"]); continue
            take = min(q, self.avail(prod["sku"]))
            if take <= 0:
                o["missing"].append(prod["sku"]); continue
            self.res[prod["sku"]] += take
            line = next((x for x in o["items"] if x["sku"] == prod["sku"]), None)
            if line:
                line["qty"] = round(line["qty"] + take, 3); line["line"] = round(line["qty"] * prod["price"], 2)
                line["short"] = line["short"] or take < q
            else:
                o["items"].append({"sku": prod["sku"], "qty": round(take, 3), "unit": prod["unit"],
                                   "line": round(take * prod["price"], 2), "short": take < q})
        o["expires"] = self.clock() + self.hold
        _retotal(o)

    def rightsize(self, o, people):
        """Trims perishables to what `people` can use before they spoil. Returns (#changed, rupees saved)."""
        saved, n = 0.0, 0
        for f in freshness(o, people):
            i = next(x for x in o["items"] if x["sku"] == f["sku"])
            step = STEP[i["unit"]]
            new = max(step, math.ceil(f["cap"] / step) * step)
            if not f["risk"] or new >= i["qty"]:
                continue
            price = self.p[i["sku"]]["price"]
            self.res[i["sku"]] -= i["qty"] - new
            saved += (i["qty"] - new) * price
            i.update(qty=new, line=round(new * price, 2), short=False); n += 1
        _retotal(o)
        return n, round(saved)

    def handle(self, phone, text):
        self.sweep()
        s = self.sessions.setdefault(phone, {"state": "new", "order": None, "lang": "en", "greeted": False, "people": 4, "addr": "home", "custom": None})
        t, o = text.strip().lower(), s["order"]
        if t in CMD["lang"]:  # change language: drop any open cart
            if o:
                self._release(o); o["status"] = "cancelled"
            s.update(state="new", order=None, lang=None, addr="home", custom=None)  # each language has its own service region
            return ASK
        if s["lang"] is None:  # language is always asked first
            pick = next((k for k, v in D["langs"].items() if t in v), None)
            if not pick:
                return ASK
            s["lang"], s["greeted"] = pick, True
            return D["msg"][pick]["hello"]
        lang, people = s["lang"], s["people"]; m = D["msg"][lang]
        if o and o["status"] == "expired":
            s.update(state="new", order=None)
            return m["expired"]
        if t in CMD["no"]:
            if o:
                self._release(o); o["status"] = "cancelled"
            s.update(state="new", order=None)
            return m["cancelled"]
        st = s["state"]
        if st == "custom_addr":  # the customer types their own address, ending with a pincode
            mp = PIN.search(text)
            line = PIN.sub("", text).strip(" ,;-")
            if not mp or len(line) < 4:
                return self._custom_ask(lang)
            if self.eta(mp[1], lang) is None:
                return m["addr_far"].format(pin=mp[1])
            s["custom"], s["addr"], s["state"] = {"line": line, "pin": mp[1]}, "custom", s.pop("prev", "review")
            a = self._a(s)
            return self._set_addr(s, o, a)
        if any(w in t for w in CMD["addr"]) and st != "awaiting_payment":
            a = _pick_addr(t, lang)
            return self._set_addr(s, o, a) if a else self._addr_prompt(lang)
        if any(w in t for w in CMD["resched"]):  # change delivery time until the order is out for delivery
            tgt = o or next((x for x in reversed(list(self.orders.values())) if x["phone"] == phone and x["status"] in ("paid", "packed")), None)
            if not tgt:
                late = any(x["phone"] == phone and x["status"] == "out_for_delivery" for x in self.orders.values())
                return m["resched_late"] if late else m["resched_none"]
            if not has_slot(t):
                return m["resched_ask"]
            tgt["slot"] = parse_slot(t, tgt["slot"])
            out = m["resched_ok"].format(slot=slot_text(tgt["slot"], m, self._eta(s)))
            if st == "timing":
                s["state"] = "address"; out += "\n" + self._addr_prompt(lang)
            return out
        if st == "awaiting_payment":
            return m["pay_wait"]
        if st in ("timing", "address", "review") and t in CMD["back"]:
            s["state"] = "ordering"
            return self._sum(o, s)
        if st == "timing":  # step 2: delivery time
            if has_slot(t):
                o["slot"] = parse_slot(t, o["slot"]); s["state"] = "address"
                return m["resched_ok"].format(slot=slot_text(o["slot"], m, self._eta(s))) + "\n" + self._addr_prompt(lang)
            return self._time_prompt(s)
        if st == "address":  # step 3: delivery address
            a = _pick_addr(t, lang)
            return self._set_addr(s, o, a) if a else self._addr_prompt(lang)
        if st == "review":  # step 4: confirm or cancel
            if t in CMD["yes"]:
                self._stamp(o, s)
                s["state"], o["status"], o["expires"] = "awaiting_payment", "awaiting_payment", self.clock() + self.hold
                return invoice(o, lang)
            return self._sum(o, s, True)
        if st in ("new", "ordering") and (t in CMD["next"] or t in CMD["yes"]):  # step 1 done: items -> timing
            if not o or not o["items"]:
                return m["cart_empty"]
            s["state"] = "timing"
            return self._time_prompt(s)
        toks = TOK.findall(t)
        if len(toks) > 1 and toks[0] in PEOPLE_W and toks[1].isdigit():
            s["people"] = people = max(1, min(12, int(toks[1])))
            return m["people"].format(n=people) + ("\n" + self._sum(o, s) if o else "")
        if t in CMD["rightsize"]:
            if not o:
                return m["cart_empty"]
            n, saved = self.rightsize(o, people)
            return (m["fc_done"].format(n=people, saved=saved) if n else m["fc_ok"].format(n=people)) + "\n" + self._sum(o, s)
        if any(w in t for w in REMOVE):
            low = t
            for w in REMOVE:
                low = low.replace(w, " ")
            gone, absent = [], []
            for c in SPLIT.split(low):
                r = parse_chunk(c)
                prod = match(r["name"])[0] if r else None
                line = next((x for x in (o["items"] if o else []) if prod and x["sku"] == prod["sku"]), None)
                if line:
                    self.res[line["sku"]] -= line["qty"]; o["items"].remove(line); gone.append(_name(line["sku"], lang))
                elif r:
                    absent.append(r["name"])
            msg = ([m["removed"].format(items=", ".join(gone))] if gone else []) + ([m["not_in_cart"].format(items=", ".join(absent))] if absent else [])
            if o and not o["items"]:
                o["status"] = "cancelled"; self._release(o); s.update(state="new", order=None)
                return "\n".join(msg + [m["cart_empty"]])
            if o:
                _retotal(o)
            return "\n".join(msg + ([self._sum(o, s)] if gone and o else []))
        new = o is None
        o = o or self._new(phone)
        self.add(o, text)
        if not o["items"]:
            if new:
                o["status"] = "cancelled"; o["held"] = False
            return (m["oos"].format(items=", ".join(_name(k, lang) for k in o["missing"])) + "\n" + m["cart_empty"]) if o["missing"] else self._welcome_or_none(s, m)
        if new:
            self.orders[o["id"]] = o
            s.update(state="ordering", order=o, greeted=True)
        return self._sum(o, s)

    def pay(self, order_id, event_id):
        """Payment webhook. Idempotent: replays of the same event_id are ignored."""
        if event_id in self.events:
            return "duplicate"
        self.events.add(event_id)
        self.sweep()
        o = self.orders.get(order_id)
        if not o:
            return "unknown_order"
        if o["status"] == "expired":  # paid late: re-take stock if still free, else refund
            if any(self.avail(i["sku"]) < i["qty"] for i in o["items"]):
                o["status"] = "refund_due"; return "refund_due"
            for i in o["items"]:
                self.res[i["sku"]] += i["qty"]
            o["held"] = True
        elif o["status"] != "awaiting_payment":
            return "ignored"
        for i in o["items"]:
            self.p[i["sku"]]["stock"] -= i["qty"]; self.res[i["sku"]] -= i["qty"]
        o["held"], o["status"], o["paid_at"] = False, "paid", self.clock()
        self.revenue += o["total"]
        s = self.sessions.get(o["phone"])
        if s and s["order"] is o:
            s.update(state="new", order=None)
        return "paid"

    def advance(self, order_id):
        """paid -> packed -> out_for_delivery (rider assigned) -> delivered. Stages cannot be skipped."""
        o = self.orders[order_id]
        if o["status"] in FLOW[:-1]:
            o["status"] = FLOW[FLOW.index(o["status"]) + 1]
            if o["status"] == "out_for_delivery":
                o["rider"] = D["riders"][sum(1 for x in self.orders.values() if x.get("rider")) % len(D["riders"])]  # English first names
        return o["status"]

    def history(self):
        """Every order, newest first, with the details the shop owner needs."""
        rows = []
        for o in sorted(self.orders.values(), key=lambda x: x.get("created", 0), reverse=True):
            a = addr_of(o)
            rows.append({"id": o["id"], "phone": o["phone"], "created": o.get("created"), "status": o["status"], "total": o["total"],
                         "items": [{"name": _name(i["sku"], "en"), "qty": i["qty"], "unit": i["unit"], "line": i["line"]} for i in o["items"]],
                         "address": ", ".join(x for x in (a["line"], a["area"], a.get("city", "")) if x) + " " + a["pin"],
                         "slot": o["slot"], "eta": o.get("eta"), "rider": o.get("rider"), "paid_at": o.get("paid_at")})
        return rows

    def owner_summary(self):
        paid = [o for o in self.orders.values() if o["status"] in FLOW]
        top = {}
        for o in paid:
            for i in o["items"]:
                top[_name(i["sku"], "en")] = top.get(_name(i["sku"], "en"), 0) + i["line"]
        revenue = round(sum(o["total"] for o in paid), 2)
        return {"orders_placed": len(self.orders), "paid": len(paid), "delivered": sum(o["status"] == "delivered" for o in paid),
                "cancelled_or_expired": sum(o["status"] in ("cancelled", "expired", "refund_due") for o in self.orders.values()),
                "revenue": revenue, "avg_order": round(revenue / len(paid), 2) if paid else 0,
                "top_items": sorted(top.items(), key=lambda kv: -kv[1])[:5]}

    def dashboard(self):
        paid = [o for o in self.orders.values() if o["status"] in FLOW]
        return {"orders": len(paid), "revenue": self.revenue,
                "low_stock": [_name(k, "en") for k in self.p if self.avail(k) <= 3],
                "stock": {_name(k, "en"): self.avail(k) for k in self.p}}
