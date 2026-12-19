"""
Pure-Python Excel (.xlsx) financial ledger workbook generator.

Uses only Python's standard library (`zipfile`, `xml.sax.saxutils`, `io`) so it
requires zero extra production packages and generates valid OOXML workbooks
with Summary and Itemized Ledger worksheets.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime
from typing import Iterable, Optional, Tuple
from xml.sax.saxutils import escape

from config.settings import DEFAULT_CURRENCY
from database.models import Transaction, TransactionType


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letters (1 -> A, 27 -> AA)."""
    res = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res.append(chr(65 + rem))
    return "".join(reversed(res))


def _sheet_xml(rows: list[list[object]], *, header_row_idx: int = 1) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for r_idx, row in enumerate(rows, start=1):
        lines.append(f'<row r="{r_idx}">')
        style_attr = ' s="1"' if r_idx == header_row_idx else ""
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if val is None or val == "":
                continue
            if isinstance(val, bool):
                lines.append(f'<c r="{ref}" t="b"{style_attr}><v>{1 if val else 0}</v></c>')
            elif isinstance(val, (int, float)):
                lines.append(f'<c r="{ref}"{style_attr}><v>{val}</v></c>')
            else:
                text_val = str(val)
                # Guard against spreadsheet formula injection
                if text_val and text_val[0] in ("=", "+", "-", "@", "\t", "\r"):
                    text_val = "'" + text_val
                escaped = escape(text_val)
                lines.append(f'<c r="{ref}" t="inlineStr"{style_attr}><is><t>{escaped}</t></is></c>')
        lines.append("</row>")
    lines.extend(["</sheetData>", "</worksheet>"])
    return "".join(lines)


def generate_ledger_xlsx_bytes(
    *,
    user_name: str,
    currency: str = DEFAULT_CURRENCY,
    entries: Iterable[Tuple[Transaction, int]],
    total_income_paise: int,
    total_expense_paise: int,
    closing_balance_paise: int,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> bytes:
    """Build a valid 2-sheet Excel (.xlsx) workbook in memory and return its bytes."""
    entries_list = list(entries)
    period_str = (
        f"{start_date.isoformat() if start_date else 'Beginning'} to "
        f"{end_date.isoformat() if end_date else date.today().isoformat()}"
    )

    summary_rows: list[list[object]] = [
        ["LEAKSEE FINANCIAL LEDGER SUMMARY", ""],
        ["Account Holder", user_name or "User"],
        ["Currency", currency],
        ["Audit Period", period_str],
        ["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")],
        ["Total Entries", len(entries_list)],
        [f"Total Income ({currency})", round(total_income_paise / 100.0, 2)],
        [f"Total Expenses ({currency})", round(total_expense_paise / 100.0, 2)],
        [f"Closing Balance ({currency})", round(closing_balance_paise / 100.0, 2)],
    ]

    ledger_rows: list[list[object]] = [
        [
            "Transaction_ID",
            "Date",
            "Type",
            "Description",
            "Category",
            "Subcategory",
            f"Debit_{currency}",
            f"Credit_{currency}",
            f"Running_Balance_{currency}",
            "Notes",
        ]
    ]

    for txn, run_bal in entries_list:
        is_income = txn.transaction_type == TransactionType.INCOME
        cat_name = txn.category.name if getattr(txn, "category", None) else "General"
        sub_name = txn.subcategory.name if getattr(txn, "subcategory", None) else ""
        amt = round(txn.amount_paise / 100.0, 2)
        ledger_rows.append(
            [
                txn.id,
                txn.transaction_date.isoformat(),
                txn.transaction_type.value if hasattr(txn.transaction_type, "value") else str(txn.transaction_type),
                txn.description or "",
                cat_name,
                sub_name,
                "" if is_income else amt,
                amt if is_income else "",
                round(run_bal / 100.0, 2),
                txn.notes or "",
            ]
        )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )
    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        '<sheet name="Summary" sheetId="1" r:id="rId1"/>'
        '<sheet name="Ledger" sheetId="2" r:id="rId2"/>'
        "</sheets>"
        "</workbook>"
    )
    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", _sheet_xml(summary_rows, header_row_idx=1))
        zf.writestr("xl/worksheets/sheet2.xml", _sheet_xml(ledger_rows, header_row_idx=1))
    return buf.getvalue()
