#!/usr/bin/env python3
"""Check a Claude-written ledger.json against the chat it came from, and recompute every number.

    python3 validate.py WORKDIR            # reads WORKDIR/ledger.json + messages.jsonl
                                           # writes WORKDIR/ledger.checked.json

Exit status: 0 clean, 1 errors (missing or invented evidence: fix ledger.json and re-run).
The language model proposes; this script disposes. Totals, balances and statuses in the
final report always come from here, never straight from the model.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

STATUSES = {"paid", "partial", "claimed", "unpaid", "cancelled"}


def rp(n) -> str:
    return "Rp" + f"{int(n):,}".replace(",", ".")


def load(workdir: Path):
    msgs = {}
    with open(workdir / "messages.jsonl", encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)
            msgs[m["id"]] = m
    ledger = json.loads((workdir / "ledger.json").read_text(encoding="utf-8"))
    return msgs, ledger


class Checker:
    def __init__(self, msgs):
        self.msgs = msgs
        self.senders = defaultdict(set)
        for m in msgs.values():
            if m["sender"]:
                self.senders[m["chat"]].add(m["sender"])

    def evidence(self, ids, where, checks, required=True):
        ids = ids or []
        if not ids and required:
            checks.append(("error", "no_evidence", f"{where}: no evidence cited"))
        bad = [i for i in ids if i not in self.msgs]
        if bad:
            checks.append(("error", "bad_evidence", f"{where}: cites message ids that do not exist: {bad}"))
        return [i for i in ids if i in self.msgs]

    def amount_in(self, value, ids):
        """Is this amount literally stated in one of the cited messages?"""
        for i in ids:
            if any(a["value"] == value for a in self.msgs[i].get("amounts", [])):
                return True
        return False


def check_order(o, ck: Checker, catalog_prices, checks):
    oid = o.get("id", "?")
    if o.get("chat") not in ck.senders:
        checks.append(("error", "unknown_chat", f"chat '{o.get('chat')}' is not in the transcript"))
    elif o.get("customer") not in ck.senders[o["chat"]]:
        checks.append(("warning", "unknown_customer", f"customer '{o.get('customer')}' never writes in chat '{o['chat']}'"))

    items_total = 0
    for n, it in enumerate(o.get("items", []), 1):
        ev = ck.evidence(it.get("evidence"), f"item {n} ({it.get('name')})", checks)
        qty, price = it.get("qty"), it.get("unit_price")
        if not isinstance(qty, (int, float)) or qty <= 0:
            checks.append(("error", "bad_qty", f"item {n} ({it.get('name')}): qty must be a positive number"))
            continue
        if price is None:
            checks.append(("warning", "no_price", f"item {n} ({it.get('name')}): price unknown, total is incomplete"))
            continue
        items_total += qty * price
        if not ck.amount_in(price, ev) and not ck.amount_in(qty * price, ev):
            cat = catalog_prices.get((it.get("name") or "").lower())
            if cat and cat[0] == price and ck.amount_in(price, cat[1]):
                pass  # stated in the price list
            else:
                checks.append(("warning", "price_not_cited",
                               f"item {n} ({it.get('name')}): {rp(price)} is not written in its cited messages"))

    ship = o.get("shipping") or {}
    fee = ship.get("fee")
    if ship and ship.get("method") not in (None, "pickup") and fee is None:
        q = ship.get("quoted")
        rng = f" (quoted {rp(q[0])}–{rp(q[1])})" if isinstance(q, list) and len(q) == 2 else ""
        checks.append(("warning", "shipping_unknown", f"shipping fee not agreed yet{rng}"))
    if fee:
        ev = ck.evidence(ship.get("evidence"), "shipping", checks)
        if not ck.amount_in(fee, ev):
            checks.append(("warning", "fee_not_cited", f"shipping {rp(fee)} is not written in its cited messages"))

    adj_total = 0
    for a in o.get("adjustments", []) or []:
        ck.evidence(a.get("evidence"), f"adjustment '{a.get('label')}'", checks)
        adj_total += a.get("amount") or 0

    computed = items_total + (fee or 0) + adj_total
    stated = o.get("total")
    if stated is not None:
        ev = ck.evidence(o.get("total_evidence"), "total", checks)
        if not ck.amount_in(stated, ev):
            checks.append(("warning", "total_not_cited", f"total {rp(stated)} is not written in its cited messages"))
        if computed and stated != computed:
            checks.append(("warning", "total_mismatch",
                           f"seller stated {rp(stated)} but items + shipping + adjustments = {rp(computed)}"))
    total = stated if stated is not None else computed

    confirmed = claimed = 0
    for n, p in enumerate(o.get("payments", []) or [], 1):
        ev = ck.evidence(p.get("evidence"), f"payment {n}", checks)
        amt = p.get("amount")
        if amt is None:
            checks.append(("warning", "payment_amount_unknown", f"payment {n}: amount not stated; assumed to cover the balance"))
            amt = max(total - confirmed - claimed, 0)
        elif not ck.amount_in(amt, ev):
            if stated is not None and amt == stated - claimed:
                checks.append(("info", "payment_equals_total",
                               f"payment {n}: customer did not write the amount; taken as the stated total {rp(amt)}"))
            else:
                checks.append(("warning", "payment_not_cited", f"payment {n}: {rp(amt)} is not written in its cited messages"))
        claimed += amt
        if p.get("confirmed_by_seller"):
            confirmed += amt
        if p.get("confirmed_by_seller") and not any(ck.msgs[i]["is_seller"] for i in ev):
            checks.append(("warning", "confirm_not_cited", f"payment {n}: marked confirmed but no seller message is cited"))

    if o.get("status") == "cancelled":
        status = "cancelled"
    elif total and confirmed >= total:
        status = "paid"
    elif confirmed > 0:
        status = "partial"
    elif claimed > 0:
        status = "claimed"
    else:
        status = "unpaid"
    if o.get("status") not in STATUSES:
        checks.append(("error", "bad_status", f"status '{o.get('status')}' is not one of {sorted(STATUSES)}"))
    elif o["status"] != status:
        checks.append(("warning", "status_overruled", f"status '{o['status']}' → '{status}' from the payments cited"))
    if status != "cancelled" and confirmed > total > 0:
        checks.append(("info", "overpaid", f"confirmed {rp(confirmed)} is {rp(confirmed - total)} more than the total"))

    f = o.get("fulfillment") or {}
    if f.get("evidence"):
        ck.evidence(f["evidence"], "fulfillment", checks)
    if f.get("type") == "delivery" and not f.get("address_known"):
        checks.append(("info", "address_missing", "delivery address not in the chat yet"))

    balance = 0 if status == "cancelled" else max(total - confirmed, 0)
    return {
        **o,
        "status": status,
        "computed_total": computed,
        "total": total,
        "confirmed_paid": confirmed,
        "claimed_paid": claimed,
        "balance": balance,
        "checks": [{"level": l, "code": c, "message": m} for l, c, m in checks],
    }


def capacity_report(ledger, orders):
    load_by = defaultdict(float)
    for o in orders:
        if o["status"] == "cancelled":
            continue
        d = (o.get("fulfillment") or {}).get("date")
        for it in o.get("items", []):
            if d and it.get("unit") and isinstance(it.get("qty"), (int, float)):
                load_by[(d, it["unit"])] += it["qty"]
    out = []
    for cap in ledger.get("business", {}).get("capacity", []) or []:
        used = load_by.get((cap["date"], cap.get("unit")), 0)
        out.append({**cap, "booked": used, "over_by": max(used - cap["limit"], 0)})
    return out


def validate(workdir: Path):
    msgs, ledger = load(workdir)
    ck = Checker(msgs)
    top = []
    if ledger.get("schema") != "wa-ledger/1":
        top.append(("warning", "schema", "schema should be 'wa-ledger/1'"))
    catalog_prices = {}
    for c in ledger.get("catalog", []) or []:
        ev = ck.evidence(c.get("evidence"), f"catalog '{c.get('name')}'", top)
        catalog_prices[(c.get("name") or "").lower()] = (c.get("price"), ev)

    ids = [o.get("id") for o in ledger.get("orders", [])]
    for dup in {i for i in ids if ids.count(i) > 1}:
        top.append(("error", "duplicate_id", f"order id {dup} is used more than once"))

    orders = [check_order(o, ck, catalog_prices, []) for o in ledger.get("orders", [])]
    known = set(ids)
    for fu in ledger.get("followups", []) or []:
        ck.evidence(fu.get("evidence"), f"follow-up for {fu.get('customer')}", top)
        if fu.get("order_id") and fu["order_id"] not in known:
            top.append(("error", "bad_order_ref", f"follow-up points at unknown order {fu['order_id']}"))
        if not (fu.get("draft") or "").strip():
            top.append(("warning", "empty_draft", f"follow-up for {fu.get('customer')} has no draft message"))
    for iss in ledger.get("issues", []) or []:
        ck.evidence(iss.get("evidence"), f"issue '{iss.get('type')}'", top, required=False)
    for qr in ledger.get("quick_replies", []) or []:
        ck.evidence(qr.get("based_on"), f"quick reply {qr.get('shortcut')}", top, required=False)

    caps = capacity_report(ledger, orders)
    live = [o for o in orders if o["status"] != "cancelled"]
    totals = {
        "orders": len(live),
        "cancelled": len(orders) - len(live),
        "booked": sum(o["total"] for o in live),
        "collected": sum(min(o["confirmed_paid"], o["total"]) for o in live),
        "to_verify": sum(o["claimed_paid"] - o["confirmed_paid"] for o in live),
        "outstanding": sum(o["balance"] for o in live),
    }
    checked = {
        **ledger,
        "orders": orders,
        "capacity_report": caps,
        "totals": totals,
        "ledger_checks": [{"level": l, "code": c, "message": m} for l, c, m in top],
    }
    (workdir / "ledger.checked.json").write_text(json.dumps(checked, ensure_ascii=False, indent=2), encoding="utf-8")
    return checked


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 1:
        sys.exit(__doc__)
    wd = Path(argv[0])
    checked = validate(wd)
    errors = warnings = 0
    print(f"Validated {len(checked['orders'])} orders → {wd}/ledger.checked.json")
    for c in checked["ledger_checks"]:
        print(f"  [{c['level']}] {c['message']}")
        errors += c["level"] == "error"
        warnings += c["level"] == "warning"
    for o in checked["orders"]:
        for c in o["checks"]:
            print(f"  [{c['level']}] {o['id']} {o.get('customer')}: {c['message']}")
            errors += c["level"] == "error"
            warnings += c["level"] == "warning"
    for cap in checked["capacity_report"]:
        if cap["over_by"]:
            print(f"  [warning] capacity {cap['date']}: {cap['booked']:g}/{cap['limit']} {cap['unit']} booked (over by {cap['over_by']:g})")
            warnings += 1
    t = checked["totals"]
    print(f"Booked {rp(t['booked'])} · collected {rp(t['collected'])} · to verify {rp(t['to_verify'])} · "
          f"outstanding {rp(t['outstanding'])}")
    print(f"{errors} error(s), {warnings} warning(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
