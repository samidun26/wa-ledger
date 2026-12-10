---
name: wa-ledger
description: Turn WhatsApp chat exports from a small seller (UMKM, home bakery, catering, pre-order/PO groups, online shop, jastip) into a checked order ledger: who ordered what, who paid, who still owes, who is waiting for a reply, what to make each day, plus ready-to-send follow-up messages in Bahasa Indonesia. Use when the user shares or mentions WhatsApp exports (.txt or .zip, "Export chat", "_chat.txt"), asks to rekap pesanan / cek siapa yang belum bayar / bikin pembukuan dari chat WA, or wants to recover orders, payments or debts buried in WhatsApp conversations.
---

# wa-ledger: WhatsApp chats → checked order ledger

Small sellers run their whole business inside WhatsApp. Orders, price changes, "udah tf ya kak",
cancellations and complaints are scattered across dozens of chats. This skill reads them the way
a careful admin would and hands back a ledger where **every number is linked to the message it
came from and recomputed by a script**.

The scripts are in `scripts/` next to this file. Run them with `python3` (standard library only).
Read `reference/ledger-schema.md` before writing the ledger, and `reference/reading-id-chats.md`
for Indonesian commerce slang.

## Workflow

### 1. Parse (deterministic)

```bash
python3 <skill-dir>/scripts/wa_parse.py <exports...> -o <workdir> [--seller "Name"] [--redact] [--since YYYY-MM-DD]
```

- Inputs: `.txt`, `.zip`, or a folder. Android/iOS, English/Indonesian, 12h/24h are detected automatically.
- `workdir` default: `./wa-ledger-out` next to the exports.
- **Use `--redact` by default** unless the user says otherwise. It masks phone numbers, bank
  account numbers and emails before you read anything (Indonesia's UU PDP data-protection law). Say that you did.
- If it exits with status 2, the seller could not be identified: ask the user which sender is
  them (the list is printed) and re-run with `--seller`.

### 2. Read and extract (your job)

Read `<workdir>/transcript.md` in full, chat by chat. For long exports, read one chat
section at a time; never skim. `<workdir>/signals.json` lists money mentions, customers waiting
for a reply and repeated questions: use it as a checklist, not as truth.

Write `<workdir>/ledger.json` following `reference/ledger-schema.md` exactly. Rules:

1. **Cite or omit.** Every item, price, fee, total and payment carries `evidence` ids. If a
   number is not in the chat, leave it `null` and raise an `issues` entry. Never estimate a price.
2. **The latest agreement wins.** Customers change quantities ("putri saljunya jadi 1 aja");
   the order reflects the final version; mention the change in `notes`.
3. **Claimed ≠ paid.** "udah tf ya kak" + screenshot is `confirmed_by_seller: false` until the
   seller writes "sudah masuk / sudah diterima / makasih tf-nya". That order is `claimed`.
4. **Group PO chats** hold many orders: one order per customer line. A later "gajadi" from
   that customer cancels it.
5. **Resolve dates** ("sabtu depan", "tgl 12", "batch 1") to ISO dates using the message's own
   date and any schedule the seller announced.
6. **Capacity**: if the seller announced a limit ("maks 15 toples", "slot Sabtu 10 loyang"),
   record it in `business.capacity`; the validator counts bookings against it.
7. Follow-ups: one per customer who needs a message (unpaid, payment to verify, unanswered question, missing
   address, balance due, complaint). Drafts follow the tone rules below.
8. Quick replies: for questions asked 2+ times (see `faq_candidates`), write a reusable answer
   built **only** from facts the seller already gave in the chats.

### 3. Validate (deterministic, mandatory)

```bash
python3 <skill-dir>/scripts/validate.py <workdir>
```

It recomputes totals, balances and statuses, checks that every cited message exists and that
amounts appear in the messages cited. **Fix every `error` and re-run until there are none.**
For warnings: fix them if you were wrong; otherwise they stay visible in the report for the
seller to decide. Never edit `ledger.checked.json` by hand.

### 4. Render

```bash
python3 <skill-dir>/scripts/render.py <workdir> [--lang id|en]
```

Use `--lang id` when the user writes in Indonesian. Produces `report.html` (open it or offer to),
`orders.csv`, `followups.md`, `quick-replies.txt`.

### 5. Report back (short)

Lead with money, then actions, using the validator's numbers:

> Rp2.620.000 belum tertagih dari 4 pesanan (Rp505.000 di antaranya katanya sudah ditransfer, cek mutasi dulu).
> 2 pelanggan menunggu balasan. Sabtu 12 Des kelebihan 3 toples dari kapasitas.

Then list the top follow-ups, and where the files are. Do not paste the whole ledger.

## Drafting follow-ups (Bahasa Indonesia)

- Match the chat: "kak" for most customers, "bu/pak/tante/ko/ci" when the chat uses them,
  formal ("Selamat siang Pak…") for corporate buyers. Keep the seller's emoji habit, but use few emoji.
- Warm before the ask; one clear ask per message; give the exact amount and the date.
- Never shame or threaten. A reminder is a "konfirmasi", not a "tagihan".
- For `verify_payment`, the draft is the thank-you to send **after** the seller checks the bank;
  say so in `why`.
- Never invent facts in a draft (shipping costs, stock, addresses). If unknown, the draft says
  the seller will check ("saya cekkan dulu ya kak").
- Bank details: name and bank only (e.g. "BCA a/n Sari Wulandari"), since the seller will add the number.

## Privacy

Everything runs locally except what you read. With `--redact`, phone numbers and accounts are
masked before you see them. Do not copy personal data (addresses, phone numbers) into the
ledger beyond what fulfilling the order needs, and never send these files anywhere unless the user asks.
