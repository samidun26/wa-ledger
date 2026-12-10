# wa-ledger

**Turn a seller's WhatsApp chats into a checked order ledger, with follow-up messages ready to send.**
A Claude Code plugin for the millions of small businesses (UMKM) that run entirely on WhatsApp.

![36-second demo: raw WhatsApp exports in, a checked ledger out, with every number linked to its source messages](docs/demo.gif)

<sub>36-second demo. [Full-quality MP4 (1080p)](docs/demo.mp4)</sub>

## The problem

In Indonesia, a home bakery, a catering kitchen or a *jastip* reseller doesn't use a POS system. They use
WhatsApp. Orders arrive as "kak mau nastar 2 ya", prices are quoted in "125rb", payments are claimed
with "udah tf ya kak" and a screenshot, quantities change three days later, and pre-order groups
mix twenty customers in one thread. At the end of the week nobody knows:

- who still owes money, and who *says* they paid but hasn't actually,
- which customers were left on read,
- whether Saturday is over-booked across five different chats.

The tools available don't fit. The free WhatsApp Business app has almost no automation. The official
API needs a paid provider and is built for enterprises. Unofficial bots get numbers banned.

## What wa-ledger does

You export your chats (WhatsApp → chat → ⋮ → *Export chat*), then in Claude Code:

```
/wa-ledger:ledger ~/Downloads/wa-exports --lang id
```

and get:

| Output | What it's for |
|---|---|
| `report.html` | Money owed (split into *collected / check your bank / still owed*), who to message today, what to make each day vs. your announced capacity, every order as a receipt with a stamp |
| Follow-up drafts | In Bahasa, matching each chat's tone (*kak / bu / ko / Bapak*), with **Copy** and **Open in WhatsApp** buttons |
| `quick-replies.txt` | Answers to the questions customers keep asking, ready for WhatsApp Business → Quick replies |
| `orders.csv` | Opens in Excel or Google Sheets |

![The report: money owed, who to message, drafted follow-ups](docs/report-top.png)

## Why you can trust the numbers

The language model reads the chats; it does **not** get the last word on money.

```
exports (.txt/.zip) ──► wa_parse.py ──► transcript.md + messages.jsonl (every message gets an id)
                         deterministic        │
                                              ▼
                                   Claude reads, writes ledger.json
                                   (every price, total and payment cites message ids)
                                              │
                                              ▼
                        validate.py ── recomputes totals, balances, statuses, capacity
                        deterministic  rejects evidence that doesn't exist
                                       flags amounts not literally in the cited message
                                              │
                                              ▼
                        render.py ──► report.html · followups.md · quick-replies.txt · orders.csv
```

- **Cite or omit.** Every number links to the WhatsApp message it came from. Click *Messages* on any
  receipt to see them.
- **Claimed ≠ paid.** "udah tf ya kak" stays `CEK MUTASI` (check your bank) until the seller confirms.
- **Status is recomputed.** If the model says *paid* but the cited payments say *claimed*, the
  validator overrules it and says so.

![Receipts with stamps: LUNAS, DP, CEK MUTASI, BELUM BAYAR, BATAL](docs/receipts.png)

## The parser handles real exports

- Android and iOS, English and Indonesian locales (`14.05` vs `2:05 PM`), `.txt` and `.zip`
- Ambiguous dates: in early December, `12/5/26` could be 12 May or 5 December. wa-ledger tries both
  readings and keeps the one where messages are in time order over the shortest period
- Indonesian money: `125rb`, `1,5jt`, `Rp85.000,-`, `250k`, `@85.000`, without mistaking `14.30`,
  `500gr` or a phone number for money
- Multi-line messages, media placeholders, deleted and edited messages, system lines, invisible iOS characters
- **`--redact`** (on by default in the command) masks phone numbers, bank accounts and emails
  *before* Claude reads anything, in line with Indonesia's data-protection law (UU PDP)

<img src="docs/phone.png" width="300" alt="The report on a phone">

## Install

```bash
# from a clone: git clone https://github.com/samidun26/wa-ledger
claude --plugin-dir /path/to/wa-ledger

# or install from GitHub as a marketplace
/plugin marketplace add samidun26/wa-ledger
/plugin install wa-ledger@wa-ledger
```

Requires only `python3` (standard library). No API keys, no WhatsApp connection, no ban risk.

## Try the demo

`examples/dapur-bu-sari/` is a fictional home bakery's December: four 1-to-1 chats and a Christmas
pre-order group, exported in three different formats. The finished output is in `workspace/`.

```bash
python3 skills/wa-ledger/scripts/wa_parse.py examples/dapur-bu-sari/exports -o /tmp/demo
cp examples/dapur-bu-sari/workspace/ledger.json /tmp/demo/
python3 skills/wa-ledger/scripts/validate.py /tmp/demo
python3 skills/wa-ledger/scripts/render.py /tmp/demo --lang id
```

What it finds: Rp2.620.000 outstanding, of which Rp505.000 is "already transferred" but unconfirmed;
two customers waiting for a reply; and Saturday 12 Dec booked for 18 jars against a limit of 15,
spread across three chats.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Layout

```
.claude-plugin/        plugin.json, marketplace.json, icon
commands/ledger.md     /wa-ledger:ledger
skills/wa-ledger/
  SKILL.md             the workflow Claude follows
  reference/           ledger schema, Indonesian seller slang
  scripts/             wa_parse.py, validate.py, render.py (stdlib only)
examples/dapur-bu-sari sample exports + finished output
tests/
```

All names, numbers and businesses in the examples are fictional.

MIT licence.
