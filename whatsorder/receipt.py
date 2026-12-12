"""Printable bill (HTML) with a thank-you note and the shop seal. Open in a browser and print to save as PDF."""
import time
from .brand import LOGO, SEAL
from .core import BY_SKU, D, REG, _name, _q, addr_of

CSS = ("body{font-family:Urbanist,'Noto Sans Devanagari','Noto Sans Tamil',sans-serif;max-width:560px;margin:24px auto;padding:0 16px;color:#1d1d1f}"
       ".h{display:flex;gap:12px;align-items:center;border-bottom:2px solid #18794e;padding-bottom:12px}.h svg{width:48px;height:48px}"
       ".h .r{margin-left:auto;text-align:right;font-size:.85rem}h1{font:600 1.3rem Fredoka,sans-serif;margin:0}table{width:100%;border-collapse:collapse;margin:14px 0}"
       "th,td{padding:6px 4px;border-bottom:1px solid #e5e5e5;text-align:left}td:last-child,th:last-child{text-align:right}"
       ".t{display:flex;justify-content:space-between;padding:3px 4px}.t.b{font:600 1.15rem Fredoka,sans-serif;border-top:2px solid #1d1d1f;margin-top:6px;padding-top:8px}"
       ".k{display:flex;gap:16px;align-items:center;margin-top:20px;background:#fff6ec;border-radius:12px;padding:14px}.k svg{width:96px;height:96px;transform:rotate(-12deg);flex:none}"
       ".m{color:#666;font-size:.85rem}")


def render_receipt(o, lang="en"):
    m, a = D["msg"][lang], addr_of(o)
    rows = "".join(f"<tr><td>{_name(i['sku'], lang)}</td><td>{_q(i['qty'])} {m[i['unit']]}</td>"
                   f"<td>₹{_q(BY_SKU[i['sku']]['price'])}</td><td>₹{_q(i['line'])}</td></tr>" for i in o["items"])
    when = time.strftime("%d %b %Y, %I:%M %p", time.localtime(o.get("paid_at", time.time())))
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{m["bill"]} {o["id"]}</title>'
            '<link href="https://fonts.googleapis.com/css2?family=Fredoka:wght@500;600&family=Urbanist:wght@400;600;700&display=swap" rel="stylesheet">'
            f'<style>{CSS}</style></head><body><div class="h">{LOGO}<div><h1>{D["shop"]}</h1><div class="m">{REG[lang]["hub"]}</div></div>'
            f'<div class="r"><b>{m["bill"]}</b><br>{m["bill_no"]}: {o["id"]}<br>{m["bill_date"]}: {when}</div></div>'
            f'<p class="m">{m["deliver_to"]}: {a["names"][lang]}, {", ".join(x for x in (a["line"], a["area"], a.get("city", "")) if x)} {a["pin"]}</p>'
            f'<table><thead><tr><th>{m["bill_item"]}</th><th>{m["bill_qty"]}</th><th>{m["bill_rate"]}</th><th>{m["bill_amt"]}</th></tr></thead><tbody>{rows}</tbody></table>'
            f'<div class="t"><span>{m["bill_delivery"]}</span><span>{m["bill_free"]}</span></div>'
            f'<div class="t b"><span>{m["total"]}</span><span>₹{_q(o["total"])}</span></div><p class="m">{m["bill_paid"]}</p>'
            f'<div class="k"><div><b>{m["bill_thanks"]}</b><p>{m["bill_thanks2"]}</p></div>{SEAL}</div>'
            f'<p class="m">{m["bill_note"]}</p></body></html>')
