"""Shared helpers for wa-ledger: WhatsApp export parsing and Indonesian money parsing.

Standard library only, so the plugin runs anywhere Claude Code runs.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

# Invisible direction marks that iOS exports sprinkle everywhere.
_INVISIBLE = dict.fromkeys(map(ord, "‎‏‪‫‬‭‮﻿⁦⁧⁨⁩"), None)
_SPACES = {ord(" "): " ", ord(" "): " ", ord(" "): " "}


def clean(s: str) -> str:
    return s.translate(_INVISIBLE).translate(_SPACES)


# ---------------------------------------------------------------------------
# Message header formats
# ---------------------------------------------------------------------------
# Android:  12/10/26, 14:05 - Name: text      (EN)
#           10/12/26 14.05 - Name: text       (ID locale uses '.' in times)
#           2026-12-10 14:05 - Name: text
# iOS:      [10/12/26 14.05.33] Name: text
#           [12/10/26, 2:05:33 PM] Name: text

_DATE = r"(?P<date>\d{1,4}[./-]\d{1,2}[./-]\d{2,4})"
_TIME = r"(?P<time>\d{1,2}[:.]\d{2}(?:[:.]\d{2})?(?:\s?[AaPp]\.?\s?[Mm]\.?)?)"
RE_IOS = re.compile(rf"^\[{_DATE},?\s{_TIME}\]\s(?P<rest>.*)$")
RE_ANDROID = re.compile(rf"^{_DATE},?\s{_TIME}\s[-–]\s(?P<rest>.*)$")

SYSTEM_HINTS = (
    "end-to-end", "end to end", "terenkripsi", "created group", "membuat grup", "added", "menambahkan",
    "left", "keluar", "joined using", "bergabung", "changed the subject", "mengubah subjek", "changed this group",
    "mengubah ikon", "changed the group", "security code", "kode keamanan", "disappearing messages",
    "pesan sementara", "is a contact", "adalah kontak", "blocked this", "memblokir", "unblocked",
)

MEDIA_PATTERNS = [
    # (regex, kind, filename group or None)
    (re.compile(r"<\s*(media omitted|media tidak disertakan)\s*>", re.I), "media", None),
    (re.compile(r"\b(image|gambar|foto) (omitted|tidak disertakan|dihilangkan)\b", re.I), "image", None),
    (re.compile(r"\b(video) (omitted|tidak disertakan|dihilangkan)\b", re.I), "video", None),
    (re.compile(r"\b(audio|pesan suara) (omitted|tidak disertakan|dihilangkan)\b", re.I), "audio", None),
    (re.compile(r"\b(sticker|stiker) (omitted|tidak disertakan|dihilangkan)\b", re.I), "sticker", None),
    (re.compile(r"\b(document|dokumen) (omitted|tidak disertakan|dihilangkan)\b", re.I), "document", None),
    (re.compile(r"<(?:attached|terlampir):\s*([^>]+)>", re.I), None, 1),
    (re.compile(r"(\S+\.(?:jpe?g|png|webp|heic|mp4|opus|pdf|webm|ogg))\s*\((?:file attached|file terlampir)\)", re.I), None, 1),
]

DELETED = re.compile(r"^(this message was deleted|you deleted this message|pesan ini telah dihapus|anda menghapus pesan ini)\.?$", re.I)
EDITED = re.compile(r"\s*<\s*(this message was edited|pesan ini diedit)\s*>\s*$", re.I)


@dataclass
class Message:
    id: str
    chat: str
    ts: str  # ISO local time, no tz (exports carry none)
    sender: str | None  # None for system messages
    text: str
    kind: str = "text"  # text | image | video | audio | sticker | document | media | system | deleted
    edited: bool = False
    is_seller: bool = False
    amounts: list = field(default_factory=list)
    tags: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


@dataclass
class RawLine:
    date: str
    time: str
    rest: str


def split_records(text: str) -> list[RawLine]:
    """Split an export into records; continuation lines belong to the previous message."""
    out: list[RawLine] = []
    for line in clean(text).splitlines():
        m = RE_IOS.match(line) or RE_ANDROID.match(line)
        if m:
            out.append(RawLine(m["date"], m["time"], m["rest"]))
        elif out:
            out[-1].rest += "\n" + line
        # lines before the first header are dropped (rare: BOM, blank lines)
    return out


def detect_date_order(dates: list[str], times: list[str] | None = None) -> str:
    """Return 'dmy', 'mdy' or 'ymd' by looking at every date in the export.

    A day above 12 settles it. When every date is ambiguous (early in a month), try both
    readings: messages are in time order, so keep the one that never goes backwards and
    spans the shortest period.
    """
    first_gt12 = second_gt12 = False
    for d in dates:
        p = re.split(r"[./-]", d)
        if len(p[0]) == 4:
            return "ymd"
        a, b = int(p[0]), int(p[1])
        first_gt12 |= a > 12
        second_gt12 |= b > 12
    if first_gt12 != second_gt12:
        return "mdy" if second_gt12 else "dmy"
    times = times or ["00:00"] * len(dates)

    def score(order):
        try:
            ts = [parse_dt(d, t, order) for d, t in zip(dates, times)]
        except ValueError:
            return (float("inf"), float("inf"))
        backwards = sum(1 for x, y in zip(ts, ts[1:]) if y < x)
        return (backwards, (max(ts) - min(ts)).total_seconds())

    return "mdy" if score("mdy") < score("dmy") else "dmy"  # tie → Indonesian default


def parse_dt(date: str, time: str, order: str) -> datetime:
    p = [int(x) for x in re.split(r"[./-]", date)]
    if order == "ymd":
        y, mo, d = p
    elif order == "mdy":
        mo, d, y = p
    else:
        d, mo, y = p
    if y < 100:
        y += 2000
    t = time.strip().lower().replace(".", ":")
    ampm = None
    m = re.search(r"([ap])\s*:?\s*m:?$", t)
    if m:
        ampm = m.group(1)
        t = t[: m.start()].strip().rstrip(":")
    parts = [int(x) for x in t.split(":") if x]
    h, mi = parts[0], parts[1]
    s = parts[2] if len(parts) > 2 else 0
    if ampm == "p" and h != 12:
        h += 12
    if ampm == "a" and h == 12:
        h = 0
    return datetime(y, mo, d, h, mi, s)


def classify(rest: str) -> tuple[str | None, str, str, bool]:
    """Return (sender, text, kind, edited)."""
    if ": " in rest:
        sender, text = rest.split(": ", 1)
        # A colon inside a system line ("X changed the subject to: Y") is rare; guard anyway.
        if any(h in sender.lower() for h in ("changed the subject", "mengubah subjek")):
            return None, rest, "system", False
    else:
        return None, rest, "system", False
    low = text.lower()
    if "end-to-end" in low and ("encrypt" in low or "terenkripsi" in low):
        return None, text, "system", False
    edited = bool(EDITED.search(text))
    text = EDITED.sub("", text)
    if DELETED.match(text.strip()):
        return sender.strip(), text.strip(), "deleted", edited
    for rx, kind, fgroup in MEDIA_PATTERNS:
        m = rx.search(text)
        if m:
            return sender.strip(), text.strip(), kind or _kind_from_filename(m.group(fgroup)), edited
    return sender.strip(), text.strip(), "text", edited


def _kind_from_filename(name: str) -> str:
    n = name.lower()
    if re.search(r"\.(jpe?g|png|webp|heic)\b", n) or "photo" in n:
        return "image"
    if re.search(r"\.(mp4|webm|mov)\b", n) or "video" in n:
        return "video"
    if re.search(r"\.(opus|ogg|m4a|mp3)\b", n) or "audio" in n:
        return "audio"
    if "sticker" in n or n.endswith(".webp"):
        return "sticker"
    return "document"


# ---------------------------------------------------------------------------
# Reading inputs: .txt, .zip (iOS/Android "export with media"), folders
# ---------------------------------------------------------------------------

_CHAT_NAME = [
    re.compile(r"^WhatsApp Chat (?:with|-)\s*(.+?)(?:\.txt|\.zip)?$", re.I),
    re.compile(r"^Chat WhatsApp (?:dengan|-)\s*(.+?)(?:\.txt|\.zip)?$", re.I),
    re.compile(r"^Obrolan WhatsApp (?:dengan|-)\s*(.+?)(?:\.txt|\.zip)?$", re.I),
]


def chat_label(filename: str) -> str:
    stem = Path(filename).name
    for rx in _CHAT_NAME:
        m = rx.match(stem)
        if m:
            return m.group(1).strip()
    return Path(stem).stem


def read_inputs(paths: list[str]) -> list[tuple[str, str, str]]:
    """Return a list of (chat_label, source_name, text)."""
    found: list[tuple[str, str, str]] = []
    for p in map(Path, paths):
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.suffix.lower() in (".txt", ".zip"):
                    found.extend(read_inputs([str(child)]))
        elif p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p) as z:
                for name in z.namelist():
                    if name.lower().endswith(".txt"):
                        raw = z.read(name)
                        found.append((chat_label(p.name), p.name, _decode(raw)))
        elif p.suffix.lower() == ".txt":
            found.append((chat_label(p.name), p.name, _decode(p.read_bytes())))
    return found


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# Indonesian money parsing
# ---------------------------------------------------------------------------
# Handles: Rp 125.000 | Rp125.000,- | 125rb | 125 ribu | 125k | 1,5jt | 1.5 juta | IDR 90.000 | 90.000
# Dots are thousands separators in Indonesian; commas are decimals.

RE_MONEY = re.compile(
    r"(?P<prefix>(?:rp|idr)\.?\s*)?"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"(?:,-)?\s*"
    r"(?P<suffix>rb|ribu|rbu|k|jt|juta|jutaan)?(?![a-z0-9])",
    re.I,
)
MONEY_CONTEXT = re.compile(r"(harga|total|ongkir|bayar|transfer|tf|dp|lunas|sisa|kurang|diskon|potong|@|jadi|cuma|aja)\s*:?\s*$", re.I)


def _to_number(num: str) -> float:
    """'1.250.000' / '1,250,000' are thousands groups; '1,5' / '1.5' are decimals."""
    g = re.match(r"\d{1,3}(?:[.,]\d{3})+", num)
    if g and g.end() >= len(num) - 3:  # whole thing is groups (+ optional ',00')
        return float(re.sub(r"[.,]", "", g.group(0)))
    return float(num.replace(",", "."))


def find_amounts(text: str) -> list[dict]:
    """Find money amounts in a message. Each hit: {value, raw, confidence}."""
    hits = []
    low = text.lower()
    for m in RE_MONEY.finditer(low):
        prefix, num, suffix = m["prefix"], m["num"], (m["suffix"] or "").lower()
        start = m.start()
        before = low[max(0, start - 14):start]
        # skip things that are clearly not money
        if re.match(r"\d+[.:]\d{2}$", num) and not prefix and not suffix:
            continue  # times like 14.30
        if re.search(r"(0|\+?62)\d{8,}", num.replace(".", "").replace(",", "")) and not prefix:
            continue  # phone / account numbers
        after = low[m.end():m.end() + 6]
        if not prefix and not suffix and re.match(r"\s*(x|pcs|pc|gr|gram|kg|ml|cm|loyang|toples|box|biji|porsi|org|orang|hari|jam|menit|tahun|thn|lusin|pack|pak)\b", after):
            continue  # quantities and measures
        value = _to_number(num)
        if suffix in ("rb", "ribu", "rbu", "k"):
            value *= 1_000
        elif suffix in ("jt", "juta", "jutaan"):
            value *= 1_000_000
        value = int(round(value))
        if prefix or suffix:
            conf = "high"
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", num) and value >= 1000:
            conf = "medium"  # Indonesian thousand grouping without Rp
        elif MONEY_CONTEXT.search(before) and value >= 1000:
            conf = "medium"
        else:
            continue
        if value < 500:  # nobody sells for Rp 300; it's a count or a typo
            continue
        hits.append({"value": value, "raw": text[m.start():m.end()].strip(), "confidence": conf})
    return hits


# ---------------------------------------------------------------------------
# Intent tags (cheap, deterministic hints so Claude can focus)
# ---------------------------------------------------------------------------

TAG_RULES = {
    "order": r"(\s-\s.*\bbatch\s*\d|\bpo\s*\d)|\b(mau \d|ambil \d+ (paket|toples|loyang|box)|saya ambil|pesan|order|mesen|pesen|mau (ambil|beli|pesan|order)|ambil \d|ikut po|join po|booking|keep|checkout|co\b|ambil ya|aku mau|saya mau)",
    "pay_claim": r"\b(sudah|udah|udh|sdh|dah)\s*(tf|transfer|trf|bayar|byr|kirim)|\bbukti (tf|transfer)|\bsudah lunas|\bsaya tf|\baku tf|\bini (bukti|tf)",
    "pay_request": r"\b(pelunasan|no\.?\s*rek|norek|rekening|transfer ke|tf ke|totalnya|total(nya)? jadi|silakan transfer|mohon (di)?transfer|dp\s*\d|dp (dulu|50)|qris|gopay|ovo|dana\b|shopeepay|bca|bri|mandiri|bni|bsi)",
    "paid_confirm": r"\b(sudah (kami |saya )?terima|udah (masuk|diterima)|sudah masuk|dana (sudah|udah) masuk|lunas ya|makasih (kak )?(tf|transfer)nya|pembayaran (diterima|masuk))",
    "shipping": r"\b(ongkir|resi|kirim|dikirim|jne|j&t|jnt|sicepat|anteraja|gosend|grabexpress|grab express|lalamove|paxel|cod\b|ambil sendiri|pickup|pick up|diambil)",
    "cancel": r"\b(batal|cancel|cancell?ed|gak jadi|ga jadi|gajadi|nggak jadi|tidak jadi|ndak jadi|refund)",
    "complaint": r"\b(kecewa|rusak|hancur|penyok|salah kirim|kurang \d|telat|kok belum|belum (sampai|nyampe|dateng|datang)|komplain|gosong|basi|keras banget)",
    "question": r"\?|\b(berapa|brp|bisa(kah)?|apakah|ready (ga|gak|nggak)|masih ada|kapan|gimana|bagaimana)\b",
    "date_ref": r"\b(besok|lusa|nanti sore|minggu depan|senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu|tgl\s*\d|tanggal\s*\d|\d{1,2}\s*(des|desember|jan|januari))\b",
    "capacity": r"\b(full\s*book|slot|kuota|maks(imal)?|max\b|sold out|habis|tutup po|close po|po ditutup|kapasitas)",
}
TAG_RX = {k: re.compile(v, re.I) for k, v in TAG_RULES.items()}


def tag(text: str, kind: str) -> list[str]:
    tags = [k for k, rx in TAG_RX.items() if rx.search(text)]
    if kind in ("image", "document", "media"):
        tags.append("attachment")
    return tags


# ---------------------------------------------------------------------------
# Redaction (UU PDP: keep personal numbers out of the model's context)
# ---------------------------------------------------------------------------

RE_PHONE = re.compile(r"(?<!\d)(?:\+?62|0)8[\d\s-]{7,14}\d(?!\d)")
RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
RE_ACCOUNT = re.compile(r"(?i)(\b(?:rek|rekening|norek|no\.? ?rek|bca|bri|bni|mandiri|bsi|jago|seabank)\b[^\n\d]{0,12})(\d[\d\s.-]{7,18}\d)")


def mask_phone(s: str) -> str:
    digits = re.sub(r"\D", "", s)
    return f"+62•••{digits[-4:]}" if len(digits) >= 4 else "+62•••"


def redact(text: str) -> str:
    text = RE_ACCOUNT.sub(lambda m: m.group(1) + "••••" + re.sub(r"\D", "", m.group(2))[-3:], text)
    text = RE_PHONE.sub(lambda m: mask_phone(m.group(0)), text)
    text = RE_EMAIL.sub("[email]", text)
    return text


def looks_like_phone(name: str) -> bool:
    return bool(re.fullmatch(r"\+?[\d\s()-]{8,20}", name or ""))
