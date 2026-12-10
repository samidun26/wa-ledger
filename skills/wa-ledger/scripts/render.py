#!/usr/bin/env python3
"""Render a validated ledger into files a seller can use today.

    python3 render.py WORKDIR [--lang en|id]

Reads WORKDIR/ledger.checked.json (from validate.py) and messages.jsonl. Writes:
  report.html        one self-contained page: money owed, who to message, what to bake, every order
  orders.csv         one row per order, opens in Excel / Google Sheets
  followups.md       the drafted WhatsApp messages, in priority order
  quick-replies.txt  paste into WhatsApp Business → Tools → Quick replies
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

L = {
    "en": dict(
        title="Order ledger", outstanding="to collect", from_orders="across {n} open orders", booked="Booked",
        collected="Collected", to_verify="Claimed, check your bank", outstanding_k="Still owed",
        waiting="{n} waiting for your reply", over="{d}: {b:g}/{l:g} {u} booked, over by {o:g}",
        todo="Message these customers", todo_sub="Drafts in their language and tone. Read, adjust, send.",
        copy="Copy", copied="Copied", open_wa="Open in WhatsApp", evidence="Messages",
        plan="What to make, by day", plan_sub="Counted from every order that is not cancelled.",
        orders="Every order", issues="Worth a look", qr="Quick replies to save",
        qr_sub="WhatsApp Business → Tools → Quick replies. Based on questions customers keep asking.",
        stamp=dict(paid="LUNAS", partial="DP", claimed="CEK MUTASI", unpaid="BELUM BAYAR", cancelled="BATAL"),
        status=dict(paid="Paid", partial="Deposit paid", claimed="Customer says paid", unpaid="Unpaid", cancelled="Cancelled"),
        reason=dict(unpaid="Unpaid", verify_payment="Check payment", answer_question="Waiting for reply",
                    confirm_details="Confirm details", balance_due="Balance due", complaint="Complaint", capacity="Capacity"),
        pri=dict(high="Today", medium="This week", low="When free"),
        ship="Shipping", tbd="not agreed", total="Total", paid="Paid", balance="Balance", due="Ready by",
        pickup="pickup", delivery="delivery", unknown="pickup or delivery?", capacity="limit",
        foot="Made with wa-ledger from {n} WhatsApp messages. Claude read the chats; validate.py recomputed every number; nothing left this computer except what you sent Claude.",
        checks="Checks", none="Nothing to chase. Every order is settled.", count="{n} open · {c} cancelled",
    ),
    "id": dict(
        title="Buku pesanan", outstanding="belum tertagih", from_orders="dari {n} pesanan", booked="Total pesanan",
        collected="Sudah masuk", to_verify="Katanya sudah tf, cek mutasi", outstanding_k="Belum dibayar",
        waiting="{n} pelanggan menunggu balasan", over="{d}: {b:g}/{l:g} {u} terpesan, lebih {o:g}",
        todo="Hubungi pelanggan ini", todo_sub="Draf pesan sudah disiapkan. Baca, sesuaikan, kirim.",
        copy="Salin", copied="Tersalin", open_wa="Buka WhatsApp", evidence="Pesan",
        plan="Yang harus dibuat, per hari", plan_sub="Dihitung dari semua pesanan yang tidak batal.",
        orders="Semua pesanan", issues="Perlu dicek", qr="Balasan cepat untuk disimpan",
        qr_sub="WhatsApp Business → Alat bisnis → Balasan cepat. Dari pertanyaan yang sering muncul.",
        stamp=dict(paid="LUNAS", partial="DP", claimed="CEK MUTASI", unpaid="BELUM BAYAR", cancelled="BATAL"),
        status=dict(paid="Lunas", partial="Baru DP", claimed="Katanya sudah tf", unpaid="Belum bayar", cancelled="Batal"),
        reason=dict(unpaid="Belum bayar", verify_payment="Cek pembayaran", answer_question="Belum dibalas",
                    confirm_details="Konfirmasi detail", balance_due="Pelunasan", complaint="Komplain", capacity="Kapasitas"),
        pri=dict(high="Hari ini", medium="Minggu ini", low="Kalau sempat"),
        ship="Ongkir", tbd="belum fix", total="Total", paid="Dibayar", balance="Sisa", due="Siap tanggal",
        pickup="ambil sendiri", delivery="dikirim", unknown="ambil atau kirim?", capacity="batas",
        foot="Dibuat dengan wa-ledger dari {n} pesan WhatsApp. Claude membaca chat; validate.py menghitung ulang semua angka.",
        checks="Catatan", none="Tidak ada yang perlu ditagih.", count="{n} aktif · {c} batal",
    ),
}

DAYS = {"en": "Mon Tue Wed Thu Fri Sat Sun".split(), "id": "Sen Sel Rab Kam Jum Sab Min".split()}
MONTHS = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
          "id": "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split()}


def rp(n) -> str:
    return "Rp" + f"{int(n or 0):,}".replace(",", ".")


def e(s) -> str:
    return escape(str(s if s is not None else ""), quote=True)


def nice_date(s, lang):
    try:
        d = date.fromisoformat(s[:10])
    except (TypeError, ValueError):
        return s or ""
    return f"{DAYS[lang][d.weekday()]} {d.day} {MONTHS[lang][d.month - 1]}"


def wa_link(customer, draft):
    digits = re.sub(r"\D", "", customer or "")
    if "•" not in (customer or "") and 9 <= len(digits) <= 15:
        if digits.startswith("0"):
            digits = "62" + digits[1:]
        return f"https://wa.me/{digits}?text={quote(draft)}"
    return f"https://wa.me/?text={quote(draft)}"  # WhatsApp asks which chat to send it to


CSS = r"""
/* VOICE work tool for a small seller: calm, exact, a little warm
   IDEA the carbon-copy buku nota every warung keeps by the till
   PICTURE one money bar (collected / to check / owed), receipts with rubber stamps
   COLOUR paper white, carbon blue ink, stamp red, WhatsApp bubble green for drafts
   TYPE Archivo for everything, heavy weights for figures
   LAYOUT blue band with the finding, then follow-ups, plan, receipts; one column on phones */
:root{color-scheme:light dark;--bg:light-dark(#fbfaf6,#10131c);--paper:light-dark(#ffffff,#171b27);--ink:light-dark(#141823,#e8eaf2);
--mute:light-dark(#5b6170,#a2a8b8);--rule:light-dark(#dfe3ee,#2a3042);--blue:light-dark(#2340c9,#8ea2ff);--band:#1d33a8;
--red:light-dark(#c8102e,#ff6b81);--amber:light-dark(#a45a00,#ffb547);--green:light-dark(#0b7a4b,#4fd69c);--bubble:light-dark(#dcf8c6,#1f3b2c)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
html{scroll-padding-top:16px}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Archivo,"Segoe UI",system-ui,sans-serif;overflow-x:clip}
.band{padding:clamp(28px,4vw,56px) max(5vw,16px)}
.wrap{max-width:1180px;margin:0 auto}
header.band{background:var(--band);color:#fff}
header .biz{font-weight:600;opacity:.85;margin:0 0 8px}
h1{font-size:clamp(34px,5.4vw,56px);line-height:1.05;letter-spacing:-.02em;margin:0 0 10px;text-wrap:balance;font-weight:800}
header .sub{margin:0;opacity:.9;max-width:62ch}
.alerts{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0 0;padding:0;list-style:none}
.alerts li{background:rgba(255,255,255,.14);border-radius:999px;padding:6px 14px;font-weight:600;font-size:14px}
.money{margin-top:28px}
.bar{display:flex;height:22px;border-radius:6px;overflow:hidden;background:rgba(255,255,255,.18)}
.bar span{display:block;height:100%}
.k{display:grid;grid-template-columns:repeat(auto-fit,minmax(10em,1fr));gap:16px;margin-top:14px}
.k div{border-top:3px solid currentColor;padding-top:8px}
.k b{display:block;font-size:clamp(22px,3vw,30px);font-weight:800;white-space:nowrap;font-variant-numeric:tabular-nums}
.k small{font-size:14px;opacity:.9}
.c1{color:#9fe8c4}.c2{color:#ffd27a}.c3{color:#ff9fb0}.c0{color:#fff}
.s1{background:#4fd69c}.s2{background:#ffc247}.s3{background:#ff6b81}
h2{font-size:clamp(24px,3vw,32px);line-height:1.1;letter-spacing:-.01em;margin:0 0 4px}
.lead{color:var(--mute);margin:0 0 20px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));gap:18px;align-items:start}
.card{background:var(--paper);border:1px solid var(--rule);border-radius:12px;padding:18px}
.fu header{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
.fu h3{margin:0;font-size:18px}
.chip{display:inline-block;font-size:13px;font-weight:700;border-radius:999px;padding:2px 10px;background:color-mix(in srgb,var(--blue) 12%,transparent);color:var(--blue);white-space:nowrap}
.chip.high{background:color-mix(in srgb,var(--red) 14%,transparent);color:var(--red)}
.chip.medium{background:color-mix(in srgb,var(--amber) 16%,transparent);color:var(--amber)}
.why{color:var(--mute);font-size:15px;margin:8px 0 12px}
.bubble{background:var(--bubble);border-radius:4px 14px 14px 14px;padding:12px 14px;white-space:pre-wrap;font-size:15px}
.acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
button,.btn{font:inherit;font-size:15px;font-weight:700;min-height:44px;padding:0 16px;border-radius:10px;border:1px solid var(--rule);background:var(--paper);color:var(--ink);cursor:pointer;display:inline-flex;align-items:center;text-decoration:none}
.btn.wa{background:var(--green);border-color:transparent;color:#fff}
button:hover,.btn:hover{border-color:var(--blue)}
button:focus-visible,.btn:focus-visible,.ev:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
.ev{font:inherit;font-size:13px;min-height:30px;padding:0 10px;border-radius:6px;border:1px dashed var(--rule);background:none;color:var(--blue);cursor:pointer;font-weight:600}
.plan{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,260px),1fr));gap:18px}
.day h3{margin:0 0 8px;font-size:20px}
.row{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid var(--rule)}
.row:last-child{border:0}
.row b{font-variant-numeric:tabular-nums;white-space:nowrap}
.meter{height:10px;border-radius:5px;background:var(--rule);overflow:hidden;margin:10px 0 4px}
.meter span{display:block;height:100%;background:var(--blue)}
.meter.over span{background:var(--red)}
.capnote{font-size:14px;color:var(--mute)}
.capnote.over{color:var(--red);font-weight:700}
.nota{position:relative;background:var(--paper);border:1px solid var(--rule);border-radius:4px;padding:18px 18px 14px;
background-image:repeating-linear-gradient(transparent 0 31px,var(--rule) 31px 32px);background-position:0 70px}
.nota .no{font-size:13px;color:var(--mute);font-weight:600;padding-right:150px}
.nota h3{margin:2px 0 2px;font-size:19px;padding-right:150px}
.nota .meta{font-size:14px;color:var(--mute);margin:0 0 10px}
.nota .row{border:0;padding:4px 0}
.nota .tot{border-top:2px solid var(--ink);margin-top:6px;padding-top:6px;font-weight:700}
.stamp{position:absolute;top:16px;right:14px;transform:rotate(-8deg);border:3px solid currentColor;border-radius:6px;padding:2px 8px;
font-weight:900;font-size:15px;letter-spacing:.04em;opacity:.85;color:var(--red);background:var(--paper)}
.stamp.paid{color:var(--green)}.stamp.partial,.stamp.claimed{color:var(--amber)}.stamp.cancelled{color:var(--mute)}
.nota.cancelled{opacity:.6}
.nota ul{margin:8px 0 0;padding-left:18px;font-size:14px;color:var(--mute)}
.nota li.warning{color:var(--amber)}.nota li.error{color:var(--red)}
.evs{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.issue{border-left:4px solid var(--amber);padding:12px 16px;background:var(--paper);border-radius:0 10px 10px 0;margin-bottom:12px}
.issue.capacity{border-color:var(--red)}
.qr pre{white-space:pre-wrap;font-family:inherit;font-size:15px;line-height:1.5;margin:8px 0 0;background:var(--bubble);border-radius:10px;padding:12px}
.qr code{font-weight:800;color:var(--blue);font-size:17px}
footer{color:var(--mute);font-size:14px;border-top:1px solid var(--rule)}
dialog{border:0;border-radius:14px;padding:0;max-width:min(560px,94vw);width:100%;background:var(--bg);color:var(--ink);box-shadow:0 20px 60px rgba(0,0,0,.35)}
dialog::backdrop{background:rgba(10,14,30,.55)}
.dlg-h{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;background:var(--band);color:#fff}
.dlg-h b{font-size:16px}.dlg-h button{min-height:36px;background:transparent;color:#fff;border-color:rgba(255,255,255,.4)}
.msgs{padding:14px;display:flex;flex-direction:column;gap:8px;max-height:65vh;overflow:auto}
.m{max-width:85%;padding:8px 12px;border-radius:4px 12px 12px 12px;background:var(--paper);border:1px solid var(--rule);font-size:15px;white-space:pre-wrap}
.m.me{align-self:flex-end;background:var(--bubble);border-color:transparent;border-radius:12px 4px 12px 12px}
.m small{display:block;color:var(--mute);font-size:13px;margin-bottom:2px}
@media(max-width:600px){.nota h3{padding-right:0}.k{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(prefers-reduced-motion:no-preference){.bar span{animation:grow .9s ease-out both}@keyframes grow{from{transform:scaleX(0);transform-origin:left}}}
"""

JS = r"""{
const M=JSON.parse(document.getElementById('msgs').textContent);
const dlg=document.getElementById('dlg'),box=dlg.querySelector('.msgs'),ttl=dlg.querySelector('.dlg-h b');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
document.addEventListener('click',ev=>{
  const b=ev.target.closest('[data-ev]');
  if(b){const ids=b.dataset.ev.split(' ');ttl.textContent=b.dataset.t||ids.join(', ');
    box.innerHTML=ids.map(i=>{const m=M[i];if(!m)return '';return `<div class="m ${m.s?'me':''}"><small>${esc(i)} · ${esc(m.w)} · ${esc(m.t)}</small>${esc(m.x)}</div>`}).join('');
    dlg.showModal();return}
  const c=ev.target.closest('[data-copy]');
  if(c){const t=document.getElementById(c.dataset.copy).textContent;const lbl=c.textContent;
    navigator.clipboard?.writeText(t).then(()=>{c.textContent=c.dataset.done;setTimeout(()=>c.textContent=lbl,1500)}).catch(()=>{});}
  if(ev.target.closest('[data-close]'))dlg.close();
});
dlg.addEventListener('click',ev=>{if(ev.target===dlg)dlg.close()});
}"""


def ev_button(ids, title, label):
    ids = [i for i in (ids or []) if i]
    if not ids:
        return ""
    return f'<button class="ev" data-ev="{e(" ".join(ids))}" data-t="{e(title)}">{e(label)} · {len(ids)}</button>'


def render_html(ck, msgs, lang):
    t = L[lang]
    biz = ck.get("business", {})
    tot = ck["totals"]
    orders = ck["orders"]
    live = [o for o in orders if o["status"] != "cancelled"]
    owed_orders = [o for o in live if o["balance"] > 0]
    caps = [c for c in ck.get("capacity_report", []) if c.get("over_by")]
    fus = sorted(ck.get("followups", []) or [], key=lambda f: {"high": 0, "medium": 1, "low": 2}.get(f.get("priority"), 3))
    waiting = sum(1 for f in fus if f.get("reason") in ("answer_question", "verify_payment"))

    cited = set()
    for o in orders:
        for k in ("items", "payments", "adjustments"):
            for x in o.get(k) or []:
                cited.update(x.get("evidence") or [])
        for k in ("shipping", "fulfillment"):
            cited.update((o.get(k) or {}).get("evidence") or [])
        cited.update(o.get("total_evidence") or [])
    for f in fus:
        cited.update(f.get("evidence") or [])
    for i in ck.get("issues", []) or []:
        cited.update(i.get("evidence") or [])
    for q in ck.get("quick_replies", []) or []:
        cited.update(q.get("based_on") or [])
    mjson = {i: {"w": msgs[i]["sender"] or "~", "t": msgs[i]["ts"].replace("T", " "), "x": msgs[i]["text"],
                 "s": msgs[i]["is_seller"]} for i in sorted(cited) if i in msgs}
    mtxt = json.dumps(mjson, ensure_ascii=False).replace("</", "<\\/")

    booked = tot["booked"] or 1
    seg = [(tot["collected"], "s1"), (tot["to_verify"], "s2"), (max(tot["outstanding"] - tot["to_verify"], 0), "s3")]
    bar = "".join(f'<span class="{c}" style="width:{v / booked * 100:.2f}%"></span>' for v, c in seg if v > 0)
    alerts = []
    if waiting:
        alerts.append(t["waiting"].format(n=waiting))
    for c in caps:
        alerts.append(t["over"].format(d=nice_date(c["date"], lang), b=c["booked"], l=c["limit"], u=c.get("unit", ""), o=c["over_by"]))

    period = sorted(m["ts"] for m in msgs.values())
    span = f"{nice_date(period[0], lang)} – {nice_date(period[-1], lang)}" if period else ""

    h = [f'<header class="band"><div class="wrap">',
         f'<p class="biz">{e(biz.get("name"))} · {e(span)}</p>',
         f'<h1>{rp(tot["outstanding"])} {e(t["outstanding"])}</h1>',
         f'<p class="sub">{e(t["from_orders"].format(n=len(owed_orders)))} · {e(t["booked"])} {rp(tot["booked"])}</p>']
    if alerts:
        h.append('<ul class="alerts">' + "".join(f"<li>{e(a)}</li>" for a in alerts) + "</ul>")
    h.append(f'<div class="money"><div class="bar" role="img" aria-label="{e(t["collected"])} {rp(tot["collected"])}, '
             f'{e(t["to_verify"])} {rp(tot["to_verify"])}, {e(t["outstanding_k"])} {rp(tot["outstanding"] - tot["to_verify"])}">{bar}</div>')
    h.append('<div class="k">'
             f'<div class="c0"><small>{e(t["booked"])}</small><b>{rp(tot["booked"])}</b></div>'
             f'<div class="c1"><small>{e(t["collected"])}</small><b>{rp(tot["collected"])}</b></div>'
             f'<div class="c2"><small>{e(t["to_verify"])}</small><b>{rp(tot["to_verify"])}</b></div>'
             f'<div class="c3"><small>{e(t["outstanding_k"])}</small><b>{rp(tot["outstanding"] - tot["to_verify"])}</b></div>'
             "</div></div></div></header>")

    # Follow-ups
    h.append(f'<section class="band"><div class="wrap"><h2>{e(t["todo"])}</h2><p class="lead">{e(t["todo_sub"])}</p>')
    if fus:
        h.append('<div class="grid">')
        for n, f in enumerate(fus):
            did = f"d{n}"
            pri = f.get("priority", "low")
            h.append(f'<article class="card fu"><header><h3>{e(f.get("customer"))}</h3>'
                     f'<span class="chip {e(pri)}">{e(t["pri"].get(pri, pri))} · {e(t["reason"].get(f.get("reason"), f.get("reason")))}</span></header>'
                     f'<p class="why">{e(f.get("why"))}</p><div class="bubble" id="{did}">{e(f.get("draft"))}</div>'
                     f'<div class="acts"><button data-copy="{did}" data-done="{e(t["copied"])}">{e(t["copy"])}</button>'
                     f'<a class="btn wa" href="{e(wa_link(f.get("customer"), f.get("draft") or ""))}" target="_blank" rel="noopener">{e(t["open_wa"])}</a>'
                     f'{ev_button(f.get("evidence"), f.get("customer"), t["evidence"])}</div></article>')
        h.append("</div>")
    else:
        h.append(f'<p>{e(t["none"])}</p>')
    h.append("</div></section>")

    # Production plan
    plan = defaultdict(lambda: defaultdict(float))
    units = {}
    for o in live:
        d = (o.get("fulfillment") or {}).get("date")
        for it in o.get("items", []):
            if d and isinstance(it.get("qty"), (int, float)):
                plan[d][it["name"]] += it["qty"]
                units[it["name"]] = it.get("unit", "")
    capmap = {c["date"]: c for c in ck.get("capacity_report", [])}
    if plan:
        h.append(f'<section class="band" style="padding-top:0"><div class="wrap"><h2>{e(t["plan"])}</h2><p class="lead">{e(t["plan_sub"])}</p><div class="plan">')
        for d in sorted(plan):
            h.append(f'<div class="card day"><h3>{e(nice_date(d, lang))}</h3>')
            for name, q in sorted(plan[d].items(), key=lambda x: -x[1]):
                h.append(f'<div class="row"><span>{e(name)}</span><b>{q:g} {e(units.get(name, ""))}</b></div>')
            c = capmap.get(d)
            if c:
                pct = min(c["booked"] / c["limit"] * 100, 100) if c["limit"] else 100
                over = " over" if c["over_by"] else ""
                h.append(f'<div class="meter{over}"><span style="width:{pct:.0f}%"></span></div>'
                         f'<div class="capnote{over}">{c["booked"]:g} / {c["limit"]:g} {e(c.get("unit", ""))} {e(t["capacity"])}'
                         + (f' · +{c["over_by"]:g}' if c["over_by"] else "") + "</div>")
            h.append("</div>")
        h.append("</div></div></section>")

    # Orders as receipts
    h.append(f'<section class="band" style="padding-top:0"><div class="wrap"><h2>{e(t["orders"])}</h2><p class="lead">{e(t["count"].format(n=len(live), c=len(orders) - len(live)))}</p><div class="grid">')
    for o in orders:
        st = o["status"]
        f = o.get("fulfillment") or {}
        ftype = {"pickup": t["pickup"], "delivery": t["delivery"]}.get(f.get("type"), t["unknown"])
        h.append(f'<article class="nota {e(st)}"><div class="stamp {e(st)}">{e(t["stamp"][st])}</div>'
                 f'<div class="no">{e(o["id"])} · {e(o.get("chat"))}</div><h3>{e(o.get("customer"))}</h3>'
                 f'<p class="meta">{e(t["due"])} {e(nice_date(f.get("date"), lang))} · {e(ftype)}</p>')
        for it in o.get("items", []):
            line = (it.get("qty") or 0) * (it.get("unit_price") or 0)
            h.append(f'<div class="row"><span>{it.get("qty", 0):g} × {e(it.get("name"))}</span><b>{rp(line)}</b></div>')
        sh = o.get("shipping") or {}
        if sh and sh.get("method") != "pickup":
            fee = sh.get("fee")
            h.append(f'<div class="row"><span>{e(t["ship"])} ({e(sh.get("method"))})</span><b>{rp(fee) if fee is not None else e(t["tbd"])}</b></div>')
        for a in o.get("adjustments") or []:
            h.append(f'<div class="row"><span>{e(a.get("label"))}</span><b>{rp(a.get("amount")) if a.get("amount") else "–"}</b></div>')
        h.append(f'<div class="row tot"><span>{e(t["total"])}</span><b>{rp(o["total"])}</b></div>'
                 f'<div class="row"><span>{e(t["paid"])}</span><b>{rp(o["confirmed_paid"])}</b></div>')
        if o["balance"]:
            h.append(f'<div class="row"><span>{e(t["balance"])}</span><b>{rp(o["balance"])}</b></div>')
        notes = [c for c in o.get("checks", []) if c["level"] in ("warning", "error")]
        if o.get("notes") or notes:
            h.append("<ul>" + (f"<li>{e(o['notes'])}</li>" if o.get("notes") else "")
                     + "".join(f'<li class="{e(c["level"])}">{e(c["message"])}</li>' for c in notes) + "</ul>")
        ev = []
        for it in o.get("items", []):
            ev += it.get("evidence") or []
        for p in o.get("payments") or []:
            ev += p.get("evidence") or []
        ev += (o.get("total_evidence") or []) + (sh.get("evidence") or []) + (f.get("evidence") or [])
        h.append(f'<div class="evs">{ev_button(sorted(set(ev)), o["id"] + " · " + str(o.get("customer")), t["evidence"])}</div></article>')
    h.append("</div></div></section>")

    issues = ck.get("issues", []) or []
    if issues:
        h.append(f'<section class="band" style="padding-top:0"><div class="wrap"><h2>{e(t["issues"])}</h2>')
        for i in issues:
            h.append(f'<div class="issue {e(i.get("type"))}"><b>{e(i.get("type", "").replace("_", " ").capitalize())}.</b> {e(i.get("detail"))} '
                     f'{ev_button(i.get("evidence"), i.get("type"), t["evidence"])}</div>')
        h.append("</div></section>")

    qrs = ck.get("quick_replies", []) or []
    if qrs:
        h.append(f'<section class="band" style="padding-top:0"><div class="wrap"><h2>{e(t["qr"])}</h2><p class="lead">{e(t["qr_sub"])}</p><div class="grid">')
        for n, q in enumerate(qrs):
            h.append(f'<div class="card qr"><code>{e(q.get("shortcut"))}</code><pre id="q{n}">{e(q.get("text"))}</pre>'
                     f'<div class="acts"><button data-copy="q{n}" data-done="{e(t["copied"])}">{e(t["copy"])}</button>'
                     f'{ev_button(q.get("based_on"), q.get("shortcut"), t["evidence"])}</div></div>')
        h.append("</div></div></section>")

    h.append(f'<footer class="band"><div class="wrap">{e(t["foot"].format(n=len(msgs)))}</div></footer>')

    return f"""<!DOCTYPE html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(biz.get("name"))} · {e(t["title"])}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;600;700;800;900&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body>
{"".join(h)}
<dialog id="dlg" aria-label="{e(t["evidence"])}"><div class="dlg-h"><b></b><button data-close>✕</button></div><div class="msgs"></div></dialog>
<script type="application/json" id="msgs">{mtxt}</script>
<script>{JS}</script>
</body></html>"""


def write_csv(path, ck):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # BOM so Excel reads emoji / Rp correctly
        w = csv.writer(f)
        w.writerow(["order_id", "customer", "chat", "ordered_at", "items", "shipping_fee", "total", "confirmed_paid",
                    "claimed_paid", "balance", "status", "ready_by", "fulfillment", "notes"])
        for o in ck["orders"]:
            items = "; ".join(f'{it.get("qty", 0):g} x {it.get("name")} @ {it.get("unit_price") or "?"}' for it in o.get("items", []))
            fee = (o.get("shipping") or {}).get("fee")
            fu = o.get("fulfillment") or {}
            w.writerow([o["id"], o.get("customer"), o.get("chat"), o.get("ordered_at"), items,
                        "" if fee is None else fee, o["total"], o["confirmed_paid"], o["claimed_paid"], o["balance"],
                        o["status"], fu.get("date", ""), fu.get("type", ""), o.get("notes", "")])


def write_followups(path, ck):
    out = ["# Follow-ups", ""]
    for f in sorted(ck.get("followups", []) or [], key=lambda f: {"high": 0, "medium": 1, "low": 2}.get(f.get("priority"), 3)):
        out += [f"## {f.get('customer')} · {f.get('priority')} · {f.get('reason')} ({f.get('order_id') or '-'})", "",
                f"_{f.get('why')}_", "", "> " + (f.get("draft") or "").replace("\n", "\n> "), "",
                f"Open: {wa_link(f.get('customer'), f.get('draft') or '')}", ""]
    Path(path).write_text("\n".join(out), encoding="utf-8")


def write_quick_replies(path, ck):
    out = []
    for q in ck.get("quick_replies", []) or []:
        out += [f"{q.get('shortcut')}", q.get("text", ""), "", "---", ""]
    Path(path).write_text("\n".join(out), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workdir")
    ap.add_argument("--lang", choices=["en", "id"], default="en")
    a = ap.parse_args(argv)
    wd = Path(a.workdir)
    chk = wd / "ledger.checked.json"
    if not chk.exists():
        sys.exit("render: run validate.py first (ledger.checked.json not found)")
    ck = json.loads(chk.read_text(encoding="utf-8"))
    msgs = {}
    with open(wd / "messages.jsonl", encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)
            msgs[m["id"]] = m
    (wd / "report.html").write_text(render_html(ck, msgs, a.lang), encoding="utf-8")
    write_csv(wd / "orders.csv", ck)
    write_followups(wd / "followups.md", ck)
    write_quick_replies(wd / "quick-replies.txt", ck)
    print(f"Wrote {wd}/report.html, orders.csv, followups.md, quick-replies.txt")


if __name__ == "__main__":
    main()
