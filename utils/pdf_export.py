"""
Leaksee — Pure-Python PDF Financial Audit Report Generator.

Generates valid PDF 1.4 documents without external native dependencies so it
works reliably in web deployments without native PDF libraries.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Iterable, Optional

from database.models import Transaction, TransactionType

# A4 Page Geometry (595 x 842 pt)
_PAGE_WIDTH = 595
_MARGIN_LEFT = 40
_MARGIN_RIGHT = 40
_PRINT_RIGHT = _PAGE_WIDTH - _MARGIN_RIGHT  # 555 pt
_TOP_Y = 795
_BOTTOM_Y = 50

# Courier fixed-width advance factor (0.60 * font_size per glyph)
_COURIER_WIDTH_FACTOR = 0.60
_TABLE_FONT_SIZE = 8.5

# Explicit Table Column Geometry (all within x = 40 .. 555 pt)
_COL_DATE_X = 40
_COL_TYPE_X = 104
_COL_CAT_X = 150
_COL_DESC_X = 256
_COL_AMT_RIGHT = 468
_COL_BAL_RIGHT = _PRINT_RIGHT  # 555

_CURRENCY_PDF_LABELS = {
    "INR": "Rs.",
    "USD": "$",
    "EUR": "EUR ",
    "GBP": "GBP ",
    "JPY": "JPY ",
    "CAD": "CAD ",
    "AUD": "AUD ",
}


def _pdf_safe_text(text: str) -> str:
    """Sanitize text for standard Type1 WinAnsi/Latin-1 PDF strings."""
    replaced = (
        str(text or "")
        .replace("₹", "Rs.")
        .replace("€", "EUR ")
        .replace("£", "GBP ")
        .replace("¥", "JPY ")
        .replace("−", "-")
        .replace("–", "-")
        .replace("—", "-")
        .replace("•", "|")
    )
    ascii_clean = replaced.encode("latin-1", "replace").decode("latin-1")
    return ascii_clean.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _truncate(text: str, max_chars: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3] + "..."


def _fmt_amt(paise: int, currency: str) -> str:
    prefix = _CURRENCY_PDF_LABELS.get(currency, f"{currency} ")
    sign = "-" if paise < 0 else ""
    return f"{sign}{prefix}{abs(paise) / 100:,.2f}"


def _text_cmd(font_tag: str, size: float, x: float, y: float, raw_text: str) -> str:
    safe = _pdf_safe_text(raw_text)
    return f"BT /{font_tag} {size:g} Tf {x:.2f} {y:.2f} Td ({safe}) Tj ET"


def _right_x(right_edge: float, size: float, text: str) -> float:
    char_w = size * _COURIER_WIDTH_FACTOR
    return max(float(_MARGIN_LEFT), right_edge - (len(text) * char_w))


def _rule_cmd(y: float) -> str:
    return f"0.5 w 0.65 0.68 0.75 RG {_MARGIN_LEFT} {y:.2f} m {_PRINT_RIGHT} {y:.2f} l S 0 0 0 RG"


def _table_header_cmds(y: float) -> list[str]:
    sz = _TABLE_FONT_SIZE
    return [
        _text_cmd("F2", sz, _COL_DATE_X, y, "DATE"),
        _text_cmd("F2", sz, _COL_TYPE_X, y, "TYPE"),
        _text_cmd("F2", sz, _COL_CAT_X, y, "CATEGORY"),
        _text_cmd("F2", sz, _COL_DESC_X, y, "DESCRIPTION"),
        _text_cmd("F2", sz, _right_x(_COL_AMT_RIGHT, sz, "AMOUNT"), y, "AMOUNT"),
        _text_cmd("F2", sz, _right_x(_COL_BAL_RIGHT, sz, "BALANCE"), y, "BALANCE"),
        _rule_cmd(y - 5),
    ]


def generate_audit_pdf_bytes(
    *,
    user_name: str,
    profession: str,
    currency: str,
    start_date: Optional[date],
    end_date: Optional[date],
    opening_balance_paise: int,
    total_credits_paise: int,
    total_debits_paise: int,
    closing_balance_paise: int,
    entries: Iterable[tuple[Transaction, int]],
) -> bytes:
    """
    Build a multi-page A4 PDF financial audit report and return raw PDF bytes.

    Each item in ``entries`` is ``(transaction, running_balance_paise)``.
    """
    entry_list = list(entries)
    period_str = (
        f"{start_date.strftime('%d %b %Y')} to {end_date.strftime('%d %b %Y')}"
        if (start_date and end_date)
        else "All-Time Records"
    )
    generated_str = datetime.now().strftime("%d %b %Y %I:%M %p")

    pages_cmds: list[str] = []
    cur_cmds: list[str] = []
    y = float(_TOP_Y)
    page_idx = 1

    def _flush_page() -> None:
        footer = _pdf_safe_text(f"Page {page_idx}  |  Leaksee Audit")
        cur_cmds.append(f"BT /F1 8 Tf {_MARGIN_LEFT} 28 Td ({footer}) Tj ET")
        pages_cmds.append("\n".join(cur_cmds))

    # Document Header & Ledger Balance Summary
    summary_items = [
        ("F2", 15, "LEAKSEE FINANCIAL AUDIT REPORT", 22),
        ("F1", 9.5, f"Account: {user_name or 'User'} ({profession or 'Individual'})  |  Currency: {currency}", 14),
        ("F1", 9.5, f"Audit Period: {period_str}  |  Generated: {generated_str}", 16),
        ("RULE", 0, "", 12),
        ("F2", 10.5, "LEDGER BALANCE SUMMARY", 15),
        ("F1", 9.5, f"Opening Balance : {_fmt_amt(opening_balance_paise, currency)}", 13),
        ("F1", 9.5, f"Total Credits   : +{_fmt_amt(total_credits_paise, currency)}", 13),
        ("F1", 9.5, f"Total Debits    : -{_fmt_amt(total_debits_paise, currency)}", 13),
        ("F2", 9.5, f"Closing Balance : {_fmt_amt(closing_balance_paise, currency)}  (Entries: {len(entry_list)})", 16),
        ("RULE", 0, "", 12),
    ]

    for kind, size, raw_text, step in summary_items:
        if kind == "RULE":
            cur_cmds.append(_rule_cmd(y + 4))
        else:
            cur_cmds.append(_text_cmd(kind, size, _MARGIN_LEFT, y, raw_text))
        y -= step

    # Table Header
    cur_cmds.extend(_table_header_cmds(y))
    y -= 15

    if not entry_list:
        cur_cmds.append(_text_cmd("F1", 9.5, _MARGIN_LEFT, y, "No transactions recorded in the selected audit window."))
        y -= 16
    else:
        sz = _TABLE_FONT_SIZE
        for txn, run_bal in entry_list:
            if y - 14 < _BOTTOM_Y:
                _flush_page()
                page_idx += 1
                cur_cmds = []
                y = float(_TOP_Y)
                cur_cmds.extend(_table_header_cmds(y))
                y -= 15

            is_inc = txn.transaction_type == TransactionType.INCOME
            t_date = (
                txn.transaction_date.strftime("%Y-%m-%d")
                if hasattr(txn.transaction_date, "strftime")
                else str(txn.transaction_date)
            )
            t_type = "CREDIT" if is_inc else "DEBIT"
            cat_name = txn.category.name if getattr(txn, "category", None) else ("Income" if is_inc else "Expense")
            if getattr(txn, "subcategory", None):
                cat_name = f"{cat_name}/{txn.subcategory.name}"

            cat_col = _truncate(cat_name, 18)
            desc_col = _truncate(txn.description or cat_name, 23)
            amt_str = ("+" if is_inc else "-") + _fmt_amt(txn.amount_paise, currency)
            bal_str = _fmt_amt(run_bal, currency)

            cur_cmds.append(_text_cmd("F1", sz, _COL_DATE_X, y, t_date))
            cur_cmds.append(_text_cmd("F1", sz, _COL_TYPE_X, y, t_type))
            cur_cmds.append(_text_cmd("F1", sz, _COL_CAT_X, y, cat_col))
            cur_cmds.append(_text_cmd("F1", sz, _COL_DESC_X, y, desc_col))
            cur_cmds.append(_text_cmd("F1", sz, _right_x(_COL_AMT_RIGHT, sz, amt_str), y, amt_str))
            cur_cmds.append(_text_cmd("F1", sz, _right_x(_COL_BAL_RIGHT, sz, bal_str), y, bal_str))
            y -= 13

    if y - 24 < _BOTTOM_Y:
        _flush_page()
        page_idx += 1
        cur_cmds = []
        y = float(_TOP_Y)

    cur_cmds.append(_rule_cmd(y + 3))
    y -= 12
    cur_cmds.append(_text_cmd("F1", 9, _MARGIN_LEFT, y, "Verified by Leaksee Offline Ledger Engine"))
    _flush_page()

    # Assemble PDF objects
    objects: list[bytes] = []
    num_pages = len(pages_cmds)
    page_obj_ids = [5 + i * 2 for i in range(num_pages)]
    kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_ids)

    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {num_pages} >>\nendobj\n".encode("latin-1"))
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>\nendobj\n")
    objects.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold /Encoding /WinAnsiEncoding >>\nendobj\n")

    for i, stream_str in enumerate(pages_cmds):
        p_id = 5 + i * 2
        c_id = p_id + 1
        stream_bytes = stream_str.encode("latin-1")
        page_obj = (
            f"{p_id} 0 obj\n"
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            f"/Contents {c_id} 0 R >>\nendobj\n"
        ).encode("latin-1")
        content_obj = (
            f"{c_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )
        objects.append(page_obj)
        objects.append(content_obj)

    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    buf = bytearray(header)
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(buf)
