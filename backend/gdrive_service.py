"""
Server-side Google Drive / Google Sheets integration.

Security design:
- Target file URL / ID is NEVER sent to or received from the browser.
- Production deployments (e.g., Vercel / Render / Cloud Run) should set private
  server-side environment variables:
    * GOOGLE_DRIVE_FILE_ID   (or GOOGLE_DRIVE_FILE_URL)
    * GOOGLE_SERVICE_ACCOUNT_JSON  (raw JSON or base64-encoded JSON)
      or GOOGLE_SERVICE_ACCOUNT_FILE (path to service account JSON key)
- If no env var is set, falls back to the Fernet-encrypted workbook reference
  stored server-side below (never exposed in plaintext or API responses).
"""
import base64
import hashlib
import io
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import List, Literal, Optional, Tuple

from cryptography.fernet import Fernet

from excel_service import (
    HEADERS,
    normalize_display_date,
    normalize_receipt_no_key,
    write_receipts_to_excel,
)
from models import ReceiptRecord

logger = logging.getLogger(__name__)

# Fernet-encrypted fallback target reference (server-side only; never exposed to browser)
_ENC_SALT = b"jalaram-seva-trust-hounslow-gdrive-v1"
_DEFAULT_PASSPHRASE = b"SJST-Hounslow-Donation-Book-2026"
_ENCRYPTED_DEFAULT_TARGET = (
    "gAAAAABrJBo1J-wJ8lHe_3GEnt-OpXR3VGqbdYyBapKaUoqldzH71Vfi5790AVTlBnIhMGTI2"
    "ItBoEZqjIzfrYFRk21CIq4o0x9kLomkHFGK1LzrYcDd0BU3354tw2EBfm5vtLp_EcVAbnIRIl"
    "dd0yY0XamaMG_npHcBBLQidcXAySqyQ234iN_2iFiv0jmis4b4gDnInm-eMtXaQdMVNWLqlze"
    "QtrNfFVHN1PzuzLZRGIVS5oeT8ceA3UY7cAXFysCyWIadf7Zw"
)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GSHEET_MIME = "application/vnd.google-apps.spreadsheet"

DEFAULT_SA_PATH = Path(__file__).resolve().parent / "google-service-account.json"


def _derive_fernet_key(passphrase: bytes) -> bytes:
    return base64.urlsafe_b64encode(
        hashlib.pbkdf2_hmac("sha256", passphrase, _ENC_SALT, 200_000, dklen=32)
    )


def _extract_drive_file_id(value: str) -> str:
    """Extract a Google Drive file ID from a URL or return a bare ID."""
    v = value.strip()
    m = re.search(r"/d/([a-zA-Z0-9_-]{15,})", v)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([a-zA-Z0-9_-]{15,})", v)
    if m:
        return m.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{15,}", v):
        return v
    raise ValueError("Configured Google Drive target reference is invalid.")


def _resolve_target_file_id() -> str:
    """
    Resolve the target Google Drive file ID strictly on the server:
    1. Private env var GOOGLE_DRIVE_FILE_ID or GOOGLE_DRIVE_FILE_URL
    2. Encrypted env var GOOGLE_DRIVE_FILE_ENC (decrypted with GOOGLE_DRIVE_SECRET_KEY)
    3. Built-in Fernet-encrypted fallback token
    """
    env_id = os.environ.get("GOOGLE_DRIVE_FILE_ID", "").strip()
    if env_id:
        return _extract_drive_file_id(env_id)

    env_url = os.environ.get("GOOGLE_DRIVE_FILE_URL", "").strip()
    if env_url:
        return _extract_drive_file_id(env_url)

    env_enc = os.environ.get("GOOGLE_DRIVE_FILE_ENC", "").strip()
    if env_enc:
        secret = os.environ.get("GOOGLE_DRIVE_SECRET_KEY", "").encode("utf-8") or _DEFAULT_PASSPHRASE
        raw = Fernet(_derive_fernet_key(secret)).decrypt(env_enc.encode("ascii")).decode("utf-8")
        return _extract_drive_file_id(raw)

    raw = Fernet(_derive_fernet_key(_DEFAULT_PASSPHRASE)).decrypt(
        _ENCRYPTED_DEFAULT_TARGET.encode("ascii")
    ).decode("utf-8")
    return _extract_drive_file_id(raw)


def _load_google_credentials():
    """
    Load Google Service Account credentials from server-side environment or local key file.
    """
    from google.oauth2 import service_account

    raw_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        try:
            if not raw_json.startswith("{"):
                raw_json = base64.b64decode(raw_json).decode("utf-8")
            info = json.loads(raw_json)
            return service_account.Credentials.from_service_account_info(
                info, scopes=GOOGLE_SCOPES
            )
        except Exception as exc:
            raise RuntimeError(
                "Invalid GOOGLE_SERVICE_ACCOUNT_JSON environment variable."
            ) from exc

    sa_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
    if sa_file:
        p = Path(sa_file)
        if not p.exists():
            raise RuntimeError(
                f"GOOGLE_SERVICE_ACCOUNT_FILE does not exist on server: {sa_file}"
            )
        return service_account.Credentials.from_service_account_file(
            str(p), scopes=GOOGLE_SCOPES
        )

    if DEFAULT_SA_PATH.exists():
        return service_account.Credentials.from_service_account_file(
            str(DEFAULT_SA_PATH), scopes=GOOGLE_SCOPES
        )

    raise RuntimeError(
        "Google Drive credentials are not configured on the server. "
        "Set the private environment variable GOOGLE_SERVICE_ACCOUNT_JSON "
        "(or place your service account key at backend/google-service-account.json) "
        "and share the Google Drive file with the service account email as Editor."
    )


def is_google_drive_configured() -> bool:
    if os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip():
        return True
    sa_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
    if sa_file and Path(sa_file).exists():
        return True
    return DEFAULT_SA_PATH.exists()


def _update_native_google_sheet(
    sheets_service,
    file_id: str,
    records: List[ReceiptRecord],
    donation_book_date: str,
    book_number: str,
    mode: Literal["replace", "append"],
) -> Tuple[int, str]:
    display_date = normalize_display_date(donation_book_date)

    meta = sheets_service.spreadsheets().get(
        spreadsheetId=file_id, fields="sheets.properties(sheetId,title)"
    ).execute()
    sheets = meta.get("sheets", [])
    desired_title = (book_number or "").strip()[:100]
    created_new_sheet = False

    if desired_title:
        matched = next(
            (s for s in sheets if s["properties"]["title"].strip().lower() == desired_title.lower()),
            None,
        )
        if matched is not None:
            sheet_title = matched["properties"]["title"]
        else:
            # Duplicate the first worksheet as an exact replica for the new book number
            template_sheet_id = sheets[0]["properties"]["sheetId"]
            dup_resp = sheets_service.spreadsheets().batchUpdate(
                spreadsheetId=file_id,
                body={
                    "requests": [
                        {
                            "duplicateSheet": {
                                "sourceSheetId": template_sheet_id,
                                "insertSheetIndex": len(sheets),
                                "newSheetName": desired_title,
                            }
                        }
                    ]
                },
            ).execute()
            sheet_title = dup_resp["replies"][0]["duplicateSheet"]["properties"]["title"]
            sheets_service.spreadsheets().values().clear(
                spreadsheetId=file_id, range=f"'{sheet_title}'!A4:G5000"
            ).execute()
            created_new_sheet = True
    else:
        sheet_title = sheets[0]["properties"]["title"]

    # Read existing values to determine append start row, Sr.No, and existing Receipt Nos
    existing = sheets_service.spreadsheets().values().get(
        spreadsheetId=file_id, range=f"'{sheet_title}'!A1:G5000"
    ).execute().get("values", [])

    start_row = 4
    next_sr = 1
    existing_by_receipt: dict[str, Tuple[int, int]] = {}  # rkey -> (sheet_row_1based, sr_no)

    if mode == "append" and len(existing) >= 4:
        last_data_row = 3
        for idx in range(3, len(existing)):
            row = existing[idx]
            if any(str(c).strip() for c in row):
                sheet_row = idx + 1
                last_data_row = sheet_row
                row_sr = sheet_row - 3
                try:
                    if len(row) > 0 and str(row[0]).strip():
                        row_sr = int(float(row[0]))
                        next_sr = max(next_sr, row_sr + 1)
                except (ValueError, IndexError):
                    pass
                rkey = normalize_receipt_no_key(row[2]) if len(row) > 2 else ""
                if rkey and rkey not in existing_by_receipt:
                    existing_by_receipt[rkey] = (sheet_row, row_sr)
        start_row = last_data_row + 1
        next_sr = max(next_sr, start_row - 3)
    elif mode == "replace" and len(existing) >= 4:
        sheets_service.spreadsheets().values().clear(
            spreadsheetId=file_id, range=f"'{sheet_title}'!A4:G5000"
        ).execute()

    header_updates = [
        {
            "range": f"'{sheet_title}'!A1:A3",
            "values": [
                [f"DONATION BOOK RECORD :  {display_date}"],
                [f"BOOK NUMBER : {book_number.strip()}"],
            ],
        },
        {
            "range": f"'{sheet_title}'!A3:G3",
            "values": [HEADERS],
        },
    ]

    row_updates_by_num: dict[int, list] = {}
    new_rows: list = []
    updated_count = 0
    inserted_count = 0

    for rec in records:
        rec_date = normalize_display_date(rec.date) if rec.date else display_date
        raw_receipt_no = (rec.receipt_no or "").strip()
        rkey = normalize_receipt_no_key(raw_receipt_no)
        receipt_no = f"'{raw_receipt_no}" if raw_receipt_no else ""
        amt = round(float(rec.amount), 2) if rec.amount is not None else ""
        tax = "Y" if str(rec.tax_relief).strip().upper() == "Y" else "N"

        if rkey and rkey in existing_by_receipt:
            target_row, existing_sr = existing_by_receipt[rkey]
            row_vals = [
                existing_sr,
                rec_date,
                receipt_no,
                rec.mode_of_payment.strip(),
                amt,
                tax,
                rec.name.strip(),
            ]
            if target_row >= start_row:
                # Already queued in new_rows in this same batch; update in place
                new_rows[target_row - start_row] = row_vals
            else:
                row_updates_by_num[target_row] = row_vals
                updated_count += 1
        else:
            target_row = start_row + len(new_rows)
            sr_no = next_sr
            next_sr += 1
            row_vals = [
                sr_no,
                rec_date,
                receipt_no,
                rec.mode_of_payment.strip(),
                amt,
                tax,
                rec.name.strip(),
            ]
            new_rows.append(row_vals)
            if rkey:
                existing_by_receipt[rkey] = (target_row, sr_no)
            inserted_count += 1

    for target_row, row_vals in sorted(row_updates_by_num.items()):
        header_updates.append({
            "range": f"'{sheet_title}'!A{target_row}:G{target_row}",
            "values": [row_vals],
        })

    if new_rows:
        end_row = start_row + len(new_rows) - 1
        header_updates.append({
            "range": f"'{sheet_title}'!A{start_row}:G{end_row}",
            "values": new_rows,
        })

    sheets_service.spreadsheets().values().batchUpdate(
        spreadsheetId=file_id,
        body={"valueInputOption": "USER_ENTERED", "data": header_updates},
    ).execute()

    sheet_note = (
        f" (created new worksheet '{sheet_title}' as replica)"
        if created_new_sheet
        else f" (worksheet '{sheet_title}')"
    )
    if updated_count and inserted_count:
        detail = f" ({updated_count} updated, {inserted_count} added)"
    elif updated_count:
        detail = f" ({updated_count} updated)"
    else:
        detail = f" ({inserted_count} added)"
    total_written = updated_count + inserted_count
    return total_written, f"Saved {total_written} receipt row(s){detail} directly in Google Drive{sheet_note}."


def write_receipts_to_google_drive(
    records: List[ReceiptRecord],
    donation_book_date: str,
    book_number: str,
    mode: Literal["replace", "append"] = "append",
) -> Tuple[str, int, bool, str]:
    """
    Update the secured Google Drive workbook directly (supports both uploaded .xlsx
    files and native Google Sheets). Never returns or logs the file URL/ID.
    """
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

    creds = _load_google_credentials()
    file_id = _resolve_target_file_id()

    drive_service = build("drive", "v3", credentials=creds, cache_discovery=False)
    meta = drive_service.files().get(
        fileId=file_id,
        fields="id,name,mimeType",
        supportsAllDrives=True,
    ).execute()
    mime_type = meta.get("mimeType", "")
    file_name = meta.get("name", "Donation Workbook")

    if mime_type == GSHEET_MIME:
        sheets_service = build("sheets", "v4", credentials=creds, cache_discovery=False)
        rows_written, msg = _update_native_google_sheet(
            sheets_service=sheets_service,
            file_id=file_id,
            records=records,
            donation_book_date=donation_book_date,
            book_number=book_number,
            mode=mode,
        )
        return "Google Drive", rows_written, False, msg

    # Default / .xlsx stored on Google Drive: download -> update with openpyxl -> re-upload in place
    tmp_dir = tempfile.mkdtemp(prefix="jalaram_gdrive_")
    tmp_xlsx = Path(tmp_dir) / "workbook.xlsx"
    try:
        request = drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)
        with io.FileIO(str(tmp_xlsx), "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()

        _, rows_written, _, local_msg = write_receipts_to_excel(
            records=records,
            donation_book_date=donation_book_date,
            book_number=book_number,
            excel_file_path=str(tmp_xlsx),
            mode=mode,
            sheet_by_book_number=True,
        )

        media = MediaFileUpload(
            str(tmp_xlsx),
            mimetype=mime_type or XLSX_MIME,
            resumable=False,
        )
        drive_service.files().update(
            fileId=file_id,
            media_body=media,
            supportsAllDrives=True,
        ).execute()

        sheet_info = ""
        if "(created new worksheet" in local_msg:
            sheet_info = " " + local_msg[local_msg.index("(created new worksheet"):]
        elif "(worksheet" in local_msg:
            sheet_info = " " + local_msg[local_msg.index("(worksheet"):]

        detail_match = re.search(r"\((\d+ updated(?:, \d+ added)?|\d+ added)\)", local_msg)
        detail_info = f" ({detail_match.group(1)})" if detail_match else ""

        logger.info("Updated Google Drive workbook '%s' (%d rows)%s%s.", file_name, rows_written, detail_info, sheet_info)
        return (
            "Google Drive",
            rows_written,
            False,
            f"Successfully saved {rows_written} receipt row(s){detail_info} directly in Google Drive ({file_name}){sheet_info}.",
        )
    finally:
        try:
            if tmp_xlsx.exists():
                tmp_xlsx.unlink()
            Path(tmp_dir).rmdir()
        except OSError:
            pass
