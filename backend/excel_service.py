import re
from datetime import datetime
from pathlib import Path
from typing import List, Literal, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.table import Table, TableStyleInfo

from models import ReceiptRecord

HEADERS = [
    "Sr.No",
    "DATE",
    "RECEIPT NO",
    "MODE OF PAYMENT",
    "AMOUNT",
    "TAX RELIEF",
    "NAME",
]


def normalize_display_date(date_str: str) -> str:
    """Convert YYYY-MM-DD or DD-MM-YYYY into DD/MM/YYYY."""
    raw = (date_str or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.strftime("%d/%m/%Y")
        except ValueError:
            continue
    return raw


def _sanitize_sheet_name(book_number: str) -> str:
    """Sanitize a book number into a valid Excel worksheet name (max 31 chars)."""
    cleaned = re.sub(r"[:\\/?*\[\]]", "", (book_number or "").strip())
    return cleaned[:31].strip()


def normalize_receipt_no_key(value) -> str:
    """Normalize a receipt number for duplicate/upsert matching within a book."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        s = str(int(value))
    else:
        s = str(value).strip().lstrip("'").strip()
        if re.fullmatch(r"\d+\.0+", s):
            s = s.split(".", 1)[0]
    if not s:
        return ""
    if s.isdigit():
        return s.lstrip("0") or "0"
    return s.lower()


def _init_worksheet_template(ws, donation_book_date: str, book_number: str) -> None:
    ws.merge_cells("A1:G1")
    ws["A1"] = f"DONATION BOOK RECORD :  {donation_book_date}"
    ws["A1"].font = Font(name="Calibri", size=14, bold=True)
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 27

    ws.merge_cells("A2:G2")
    ws["A2"] = f"BOOK NUMBER : {book_number}".rstrip() if book_number else "BOOK NUMBER : "
    ws["A2"].font = Font(name="Calibri", size=11, bold=True)
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center")

    header_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True)
    for col_idx, text in enumerate(HEADERS, start=1):
        cell = ws.cell(row=3, column=col_idx, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    col_widths = {
        "A": 9,
        "B": 14,
        "C": 14,
        "D": 21,
        "E": 13,
        "F": 13,
        "G": 45,
    }
    for col_letter, width in col_widths.items():
        ws.column_dimensions[col_letter].width = width


def _create_template_workbook(
    donation_book_date: str,
    book_number: str,
    sheet_title: str = "Sheet1",
) -> openpyxl.Workbook:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title or "Sheet1"
    _init_worksheet_template(ws, donation_book_date, book_number)
    return wb


def _find_first_empty_data_row(ws) -> int:
    row = 4
    while row <= ws.max_row:
        vals = [ws.cell(row=row, column=c).value for c in range(1, 8)]
        if all(v is None or str(v).strip() == "" for v in vals):
            return row
        row += 1
    return max(4, ws.max_row + 1)


def _clear_data_rows(ws) -> None:
    if ws.max_row >= 4:
        for r in range(4, ws.max_row + 1):
            for c in range(1, 8):
                ws.cell(row=r, column=c).value = None


def _unique_table_name(wb: openpyxl.Workbook) -> str:
    existing = set()
    for sheet in wb.worksheets:
        for name in sheet.tables.keys():
            existing.add(name.lower())
    idx = 1
    while f"table{idx}" in existing:
        idx += 1
    return f"Table{idx}"


def _update_or_create_table(wb: openpyxl.Workbook, ws, last_row: int) -> None:
    table_end = max(4, last_row)
    ref = f"A3:G{table_end}"
    if ws.tables:
        for tbl in ws.tables.values():
            tbl.ref = ref
            if tbl.autoFilter is not None:
                tbl.autoFilter.ref = ref
    else:
        tab = Table(displayName=_unique_table_name(wb), ref=ref)
        tab.tableStyleInfo = TableStyleInfo(
            name="TableStyleLight17",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(tab)


def write_receipts_to_excel(
    records: List[ReceiptRecord],
    donation_book_date: str,
    book_number: str,
    excel_file_path: str,
    mode: Literal["replace", "append"] = "replace",
    sheet_by_book_number: bool = False,
) -> Tuple[str, int, bool, str]:
    """
    Write receipt records to the specified Excel file using openpyxl.
    When sheet_by_book_number=True and book_number is provided, selects the
    worksheet matching book_number or creates a new worksheet for it.
    Returns (actual_saved_path, rows_written, saved_as_copy, message).
    """
    display_date = normalize_display_date(donation_book_date)
    target_path = Path(excel_file_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    desired_sheet = _sanitize_sheet_name(book_number) if sheet_by_book_number else ""
    created_new_sheet = False

    if target_path.exists():
        wb = openpyxl.load_workbook(target_path)
        if desired_sheet:
            matched_name = next(
                (s for s in wb.sheetnames if s.strip().lower() == desired_sheet.lower()),
                None,
            )
            if matched_name is not None:
                ws = wb[matched_name]
            else:
                # Create an exact replica of the existing first worksheet (preserving all styles,
                # merges, column widths, row heights, and page setup), then clear old data rows.
                template_ws = wb.worksheets[0]
                ws = wb.copy_worksheet(template_ws)
                ws.title = desired_sheet
                # Remove copied tables so we don't collide with existing table names
                for tbl_name in list(ws.tables.keys()):
                    del ws.tables[tbl_name]
                _clear_data_rows(ws)
                created_new_sheet = True
        else:
            ws = wb.active
    else:
        wb = _create_template_workbook(
            display_date, book_number, sheet_title=desired_sheet or "Sheet1"
        )
        ws = wb.active
        created_new_sheet = bool(desired_sheet)

    # Update header metadata rows
    ws["A1"] = f"DONATION BOOK RECORD :  {display_date}"
    ws["A2"] = f"BOOK NUMBER : {book_number}".strip() if book_number else "BOOK NUMBER : "

    # Ensure Row 3 headers exist
    for col_idx, header in enumerate(HEADERS, start=1):
        if not ws.cell(row=3, column=col_idx).value:
            ws.cell(row=3, column=col_idx, value=header)

    existing_by_receipt: dict[str, int] = {}
    last_used_row = 3
    if mode == "replace":
        _clear_data_rows(ws)
        next_row = 4
        next_sr = 1
    else:
        max_sr = 0
        for r in range(4, ws.max_row + 1):
            vals = [ws.cell(row=r, column=c).value for c in range(1, 8)]
            if any(v is not None and str(v).strip() != "" for v in vals):
                last_used_row = r
                rkey = normalize_receipt_no_key(vals[2])
                if rkey and rkey not in existing_by_receipt:
                    existing_by_receipt[rkey] = r
                try:
                    if vals[0] is not None and str(vals[0]).strip() != "":
                        max_sr = max(max_sr, int(float(vals[0])))
                except (ValueError, TypeError):
                    pass
        next_row = last_used_row + 1
        next_sr = max(max_sr + 1, next_row - 3)

    thin_side = Side(style="thin", color="D9D9D9")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    updated_count = 0
    inserted_count = 0

    for rec in records:
        rec_date = normalize_display_date(rec.date) if rec.date else display_date
        receipt_no = str(rec.receipt_no or "").strip()
        rkey = normalize_receipt_no_key(receipt_no)
        mode_of_payment = str(rec.mode_of_payment or "").strip()
        amount_val = float(rec.amount) if rec.amount is not None else None
        tax_relief = "Y" if str(rec.tax_relief).strip().upper() == "Y" else "N"
        name = str(rec.name or "").strip()

        if rkey and rkey in existing_by_receipt:
            target_row = existing_by_receipt[rkey]
            existing_sr = ws.cell(row=target_row, column=1).value
            try:
                sr_no = int(float(existing_sr)) if existing_sr is not None and str(existing_sr).strip() != "" else (target_row - 3)
            except (ValueError, TypeError):
                sr_no = target_row - 3
            updated_count += 1
        else:
            target_row = next_row
            sr_no = next_sr
            if rkey:
                existing_by_receipt[rkey] = target_row
            next_row += 1
            next_sr += 1
            inserted_count += 1

        last_used_row = max(last_used_row, target_row)

        c1 = ws.cell(row=target_row, column=1, value=sr_no)
        c2 = ws.cell(row=target_row, column=2, value=rec_date)
        c3 = ws.cell(row=target_row, column=3, value=receipt_no)
        c4 = ws.cell(row=target_row, column=4, value=mode_of_payment)
        c5 = ws.cell(row=target_row, column=5, value=amount_val)
        c6 = ws.cell(row=target_row, column=6, value=tax_relief)
        c7 = ws.cell(row=target_row, column=7, value=name)

        c1.alignment = Alignment(horizontal="center", vertical="center")
        c2.alignment = Alignment(horizontal="center", vertical="center")
        c3.alignment = Alignment(horizontal="center", vertical="center")
        c3.number_format = "@"  # Preserve leading zeros (e.g. 04353)
        c4.alignment = Alignment(horizontal="center", vertical="center")
        c5.alignment = Alignment(horizontal="right", vertical="center")
        if amount_val is not None:
            # Pure numeric value in cell (no currency sign in raw value), formatted as GBP
            c5.number_format = "#,##0.00"
        c6.alignment = Alignment(horizontal="center", vertical="center")
        c7.alignment = Alignment(horizontal="left", vertical="center")

        for c in (c1, c2, c3, c4, c5, c6, c7):
            c.border = cell_border

    last_row = max(4, last_used_row)
    _update_or_create_table(wb, ws, last_row)

    sheet_note = (
        f" (created new worksheet '{ws.title}')"
        if created_new_sheet
        else (f" (worksheet '{ws.title}')" if desired_sheet else "")
    )
    if updated_count and inserted_count:
        detail = f"{updated_count} updated, {inserted_count} added"
    elif updated_count:
        detail = f"{updated_count} updated"
    else:
        detail = f"{inserted_count} added"

    try:
        wb.save(target_path)
        return (
            str(target_path),
            len(records),
            False,
            f"Successfully saved {len(records)} receipt(s) ({detail}) to {target_path}{sheet_note}",
        )
    except PermissionError:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        copy_path = target_path.with_name(f"{target_path.stem}_{stamp}{target_path.suffix}")
        wb.save(copy_path)
        return (
            str(copy_path),
            len(records),
            True,
            (
                f"Target file '{target_path.name}' is currently open in Excel. "
                f"Saved updated workbook to '{copy_path}' instead."
            ),
        )
