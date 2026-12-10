#!/usr/bin/env python3
"""Parse WhatsApp chat exports into a clean, evidence-addressable workspace.

    python3 wa_parse.py EXPORTS... -o WORKDIR [--seller NAME] [--redact] [--since YYYY-MM-DD]

EXPORTS may be .txt files, .zip files ("Export chat → Include media"), or folders of them.
Android and iOS, English and Indonesian locales, 12h and 24h clocks are detected automatically.

Writes into WORKDIR:
  messages.jsonl   one message per line, each with a stable id (m0001...) used as evidence
  transcript.md    compact, annotated transcript for Claude to read
  signals.json     deterministic findings: money mentions, intents, customers waiting on a reply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wa_common import (  # noqa: E402
    Message, classify, detect_date_order, find_amounts, looks_like_phone, mask_phone,
    parse_dt, read_inputs, redact, split_records, tag,
)


def parse(paths, seller=None, do_redact=False, since=None, date_order="auto"):
    chats = read_inputs(paths)
    if not chats:
        sys.exit("wa_parse: no .txt or .zip WhatsApp exports found in: " + ", ".join(paths))

    messages: list[Message] = []
    chat_meta = []
    n = 0
    for label, source, text in chats:
        recs = split_records(text)
        if not recs:
            print(f"wa_parse: warning: {source} has no recognisable WhatsApp lines, skipped", file=sys.stderr)
            continue
        order = date_order if date_order != "auto" else detect_date_order([r.date for r in recs], [r.time for r in recs])
        chat_label = mask_phone(label) if do_redact and looks_like_phone(label) else label
        count = 0
        for r in recs:
            try:
                ts = parse_dt(r.date, r.time, order)
            except (ValueError, IndexError):
                continue
            if since and ts < since:
                continue
            sender, body, kind, edited = classify(r.rest)
            if do_redact:
                body = redact(body)
                if sender and looks_like_phone(sender):
                    sender = mask_phone(sender)
            n += 1
            count += 1
            messages.append(Message(
                id=f"m{n:04d}", chat=chat_label, ts=ts.isoformat(timespec="minutes"), sender=sender,
                text=body, kind=kind, edited=edited,
                amounts=find_amounts(body) if kind == "text" else [],
                tags=tag(body, kind) if kind != "system" else [],
            ))
        chat_meta.append({"chat": chat_label, "source": source, "date_order": order, "messages": count})

    seller_name, seller_reason = resolve_seller(messages, chat_meta, seller)
    for m in messages:
        m.is_seller = bool(seller_name) and m.sender == seller_name
    return messages, chat_meta, seller_name, seller_reason


def resolve_seller(messages, chat_meta, explicit):
    senders_by_chat = defaultdict(set)
    for m in messages:
        if m.sender:
            senders_by_chat[m.chat].add(m.sender)
    if explicit:
        known = {s for ss in senders_by_chat.values() for s in ss}
        if explicit not in known:
            close = [s for s in known if explicit.lower() in s.lower()]
            if len(close) == 1:
                return close[0], f"matched --seller '{explicit}' to sender '{close[0]}'"
            return explicit, f"--seller '{explicit}' never appears as a sender; check spelling. Senders: {sorted(known)}"
        return explicit, "given with --seller"
    # The seller is the one person present in every chat.
    if len(senders_by_chat) > 1:
        common = set.intersection(*senders_by_chat.values())
        if len(common) == 1:
            return common.pop(), "the only sender present in every chat"
    # One-to-one chat named after the customer: the seller is the other participant.
    for chat, senders in senders_by_chat.items():
        others = [s for s in senders if s != chat]
        if chat in senders and len(others) == 1:
            return others[0], f"chat is named after the customer '{chat}'"
    counts = Counter(m.sender for m in messages if m.sender)
    return None, f"could not tell who the seller is; ask the user and re-run with --seller. Senders: {dict(counts)}"


def signals(messages, seller):
    by_chat = defaultdict(list)
    for m in messages:
        by_chat[m.chat].append(m)

    waiting = []
    per_chat = []
    for chat, ms in by_chat.items():
        talk = [m for m in ms if m.sender]
        if not talk:
            continue
        last = talk[-1]
        last_seller = next((m for m in reversed(talk) if m.is_seller), None)
        if seller and not last.is_seller and set(last.tags) & {"question", "order", "pay_claim", "complaint", "attachment"}:
            # customer spoke last, about something that needs an answer
            pending = [m for m in talk if not m.is_seller and (not last_seller or m.ts > last_seller.ts)]
            waiting.append({
                "chat": chat, "customer": last.sender, "since": pending[0].ts, "messages": [m.id for m in pending],
                "last_text": last.text[:160], "tags": sorted({t for m in pending for t in m.tags}),
            })
        tags = defaultdict(list)
        for m in ms:
            for t in m.tags:
                tags[t].append(m.id)
        per_chat.append({
            "chat": chat,
            "participants": sorted({m.sender for m in talk}),
            "first": ms[0].ts, "last": ms[-1].ts, "messages": len(ms),
            "money_mentions": [{"id": m.id, "by_seller": m.is_seller, **a} for m in ms for a in m.amounts],
            "tags": dict(tags),
        })
    # Repeated customer questions → candidates for WhatsApp Business "Quick replies"
    q = Counter()
    examples = defaultdict(list)
    topics = {  # first match wins, so a shipping question is not also counted as a price question
        "shipping cost / area": ("ongkir", "kirim ke", "bisa kirim", "luar kota"),
        "PO schedule / cut-off": ("po kapan", "tutup po", "close po", "ikut po", "kapan dikirim", "kapan jadi", "kapan ready"),
        "stock / still available": ("ready", "masih ada", "masih bisa", "sisa", "habis"),
        "payment methods": ("rekening", "norek", "qris", "cod", "bayar pakai", "bisa tf"),
        "pickup / address": ("alamat", "ambil di", "lokasi", "share loc", "pickup"),
        "price / price list": ("berapa", "brp", "harga", "pricelist", "price list", "list harga"),
    }
    for m in messages:
        if m.is_seller or "question" not in m.tags:
            continue
        low = m.text.lower()
        topic = next((t for t, keys in topics.items() if any(k in low for k in keys)), None)
        if topic:
            q[topic] += 1
            if len(examples[topic]) < 4:
                examples[topic].append(m.id)
    faq = [{"topic": t, "count": c, "examples": examples[t]} for t, c in q.most_common() if c >= 2]
    return {"seller": seller, "waiting_for_reply": waiting, "faq_candidates": faq, "chats": per_chat}


def write_transcript(path: Path, messages, chat_meta, seller, seller_reason):
    by_chat = defaultdict(list)
    for m in messages:
        by_chat[m.chat].append(m)
    lines = [
        "# WhatsApp transcript (wa-ledger)",
        "",
        f"Seller: **{seller or 'UNKNOWN'}** ({seller_reason}). Seller lines are marked with `*`.",
        "Annotations: `{Rp…}` = money the parser read, `[tag]` = intent hint. Cite message ids (m0001) as evidence.",
        "",
    ]
    for meta in chat_meta:
        ms = by_chat.get(meta["chat"], [])
        if not ms:
            continue
        lines.append(f"## Chat: {meta['chat']}  ({meta['source']}, {len(ms)} msgs, {ms[0].ts[:10]} → {ms[-1].ts[:10]})")
        for m in ms:
            when = m.ts.replace("T", " ")
            if m.kind == "system":
                lines.append(f"{m.id} {when} ~ {m.text}")
                continue
            who = f"{m.sender}{'*' if m.is_seller else ''}"
            body = m.text.replace("\n", " / ") if m.kind == "text" else f"<{m.kind}>"
            if m.kind == "deleted":
                body = "<deleted>"
            ann = "".join(f" {{Rp{v:,}}}".replace(",", ".") for v in dict.fromkeys(a["value"] for a in m.amounts))
            tags = [t for t in m.tags if t not in ("question",)]
            tg = f" [{', '.join(tags)}]" if tags else ""
            ed = " (edited)" if m.edited else ""
            lines.append(f"{m.id} {when} {who}: {body}{ed}{ann}{tg}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("-o", "--out", required=True, help="workspace folder to write into")
    ap.add_argument("--seller", help="the business's WhatsApp display name, exactly as in the export")
    ap.add_argument("--redact", action="store_true", help="mask phone numbers, bank accounts and emails")
    ap.add_argument("--since", help="ignore messages before this date (YYYY-MM-DD)")
    ap.add_argument("--date-order", choices=["auto", "dmy", "mdy", "ymd"], default="auto")
    a = ap.parse_args(argv)

    since = datetime.fromisoformat(a.since) if a.since else None
    messages, chat_meta, seller, reason = parse(a.inputs, a.seller, a.redact, since, a.date_order)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "messages.jsonl", "w", encoding="utf-8") as f:
        for m in messages:
            f.write(json.dumps(m.to_dict(), ensure_ascii=False) + "\n")
    sig = signals(messages, seller)
    sig["seller_reason"] = reason
    sig["redacted"] = a.redact
    sig["sources"] = chat_meta
    (out / "signals.json").write_text(json.dumps(sig, ensure_ascii=False, indent=2), encoding="utf-8")
    write_transcript(out / "transcript.md", messages, chat_meta, seller, reason)

    money = sum(len(c["money_mentions"]) for c in sig["chats"])
    print(f"Parsed {len(messages)} messages from {len(chat_meta)} chat(s) → {out}/")
    print(f"Seller: {seller or 'UNKNOWN'} ({reason})")
    print(f"Money mentions: {money}   Customers waiting for a reply: {len(sig['waiting_for_reply'])}   "
          f"Repeated questions: {len(sig['faq_candidates'])}")
    if not seller:
        sys.exit(2)


if __name__ == "__main__":
    main()
