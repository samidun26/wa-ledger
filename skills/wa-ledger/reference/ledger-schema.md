# `ledger.json` — the contract between Claude and the scripts

Claude writes this file. `validate.py` re-computes every derived number from it and refuses
evidence that does not exist. `render.py` only reads the validated output (`ledger.checked.json`).

**Golden rule: every number and every claim carries `evidence`: a list of message ids (`m0042`)
from `transcript.md` that a human can click and read.** If you cannot cite it, do not write it;
put it in `issues` as a question instead.

```jsonc
{
  "schema": "wa-ledger/1",
  "business": {
    "name": "Dapur Bu Sari",            // the seller's display name
    "currency": "IDR",
    "as_of": "2026-12-10T12:00",        // time of the newest message, or now
    "capacity": [                       // limits the seller announced (optional)
      { "date": "2026-12-12", "limit": 15, "unit": "toples", "evidence": ["m0032"] }
    ]
  },
  "catalog": [                          // prices the seller quoted (optional but helps checks)
    { "name": "Nastar 500gr", "price": 125000, "unit": "toples", "evidence": ["m0032"] }
  ],
  "orders": [
    {
      "id": "ORD-01",                   // ORD-01, ORD-02… in order of ordered_at
      "chat": "Rina Kurnia",            // chat label exactly as in transcript.md
      "customer": "Rina Kurnia",        // sender name exactly as in transcript.md
      "ordered_at": "2026-12-01T09:31",
      "items": [
        { "name": "Nastar 500gr", "qty": 2, "unit": "toples", "unit_price": 125000,
          "evidence": ["m0056", "m0058"] }  // where the customer asked + where the price was stated
      ],
      "shipping": { "method": "GoSend", "fee": 25000, "evidence": ["m0058"] },
      //  pickup: { "method": "pickup", "fee": 0, "evidence": [...] }
      //  fee unknown: "fee": null, plus "quoted": [20000, 25000] if a range was quoted
      "adjustments": [                  // discounts (negative), bonuses (0), extra charges
        { "label": "Bonus kastengel kecil for broken cookies", "amount": 0, "evidence": ["m0025"] }
      ],
      "total": 410000,                  // the total the SELLER stated, if one was stated
      "total_evidence": ["m0058"],      // else omit total; the validator computes one
      "payments": [
        { "amount": 410000, "at": "2026-12-01T10:05", "method": "transfer BCA",
          "proof": true,                // customer sent a screenshot/attachment
          "confirmed_by_seller": true,  // seller said "sudah masuk" / "sudah diterima"
          "evidence": ["m0059", "m0060", "m0061"] }
      ],
      "status": "paid",                 // paid | partial | claimed | unpaid | cancelled
      "fulfillment": {
        "type": "delivery",             // delivery | pickup | unknown
        "date": "2026-12-12",           // when it must be ready (resolve "sabtu depan" to a date)
        "address_known": true,
        "evidence": ["m0057", "m0061"]
      },
      "notes": "Address: patokan masjid",  // short, factual; personal data only if needed to fulfil
      "confidence": "high"              // high | medium | low
    }
  ],
  "followups": [
    {
      "chat": "+62 812-0000-4417", "customer": "+62 812-0000-4417", "order_id": "ORD-03",
      "reason": "unpaid",               // unpaid | verify_payment | answer_question | confirm_details
                                        // | balance_due | complaint | capacity
      "priority": "high",               // high (money or a deadline ≤ 2 days) | medium | low
      "why": "Promised to transfer on 5 Dec, reminded 6 Dec, nothing since. Pickup is Sat 12 Dec.",
      "draft": "Halo kak 😊 ...",        // ready-to-send Bahasa Indonesia, matches the chat's tone
      "evidence": ["m0017", "m0019"]
    }
  ],
  "issues": [
    { "type": "amount_mismatch",        // amount_mismatch | capacity | ambiguous | complaint | other
      "detail": "Paid Rp785.000 but items total Rp770.000 and shipping was quoted Rp20–25rb.",
      "evidence": ["m0036", "m0046"] }
  ],
  "quick_replies": [                    // for WhatsApp Business → Tools → Quick replies
    { "shortcut": "/ongkir",
      "text": "Ongkir pakai GoSend/GrabExpress sesuai jarak kak ...",
      "based_on": ["m0022", "m0035", "m0050", "m0054"] }
  ]
}
```

## Status rules (the validator enforces these; you may be overruled)

| status      | meaning                                                                  |
|-------------|--------------------------------------------------------------------------|
| `cancelled` | the customer or seller called it off; excluded from totals               |
| `paid`      | payments **confirmed by the seller** cover the total                     |
| `partial`   | some confirmed payment, but less than the total (e.g. a DP)              |
| `claimed`   | the customer says they paid (often with a screenshot) but the seller has not confirmed. Money to *check in the bank app*, not money in hand |
| `unpaid`    | no payment at all                                                        |

## What the validator recomputes and adds

`computed_total`, `confirmed_paid`, `claimed_paid`, `balance`, `status` (recomputed), and per order
`checks`: a list of `{level: error|warning|info, code, message}`. Plus `capacity_report`
(units promised per date vs. announced limit) and `totals` for the whole ledger.
