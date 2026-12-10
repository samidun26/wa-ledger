---
description: Build a checked order ledger and follow-up messages from WhatsApp chat exports
argument-hint: <exports .txt/.zip/folder> [--seller "Name"] [--no-redact] [--lang id|en]
---

Use the **wa-ledger** skill on: $ARGUMENTS

If no path was given, look for WhatsApp exports (`*.txt` starting with "WhatsApp Chat",
"Chat WhatsApp", `_chat.txt`, or `.zip` exports) in the current folder and ask which to use.

Run the full workflow: parse (with `--redact` unless `--no-redact` was given), read every chat,
write `ledger.json`, validate until there are no errors, render the report, then give me the
short money-first summary and where the files are.
