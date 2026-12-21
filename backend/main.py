import logging
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response

from excel_service import normalize_display_date, write_receipts_to_excel
from gdrive_service import is_google_drive_configured, write_receipts_to_google_drive
from models import (
    ExportExcelRequest,
    ExportExcelResponse,
    ProcessFolderRequest,
    ProcessResponse,
    ReceiptRecord,
)
from ocr_pipeline import SUPPORTED_EXTENSIONS, ReceiptOCRPipeline, list_receipt_images

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

pipeline = ReceiptOCRPipeline()
PROJECT_ROOT = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=pipeline.warmup, daemon=True).start()
    yield


app = FastAPI(
    title="Jalaram Seva Trust Receipt OCR & Excel API",
    description="FastAPI service using OpenCV, RapidOCR/PaddleOCR, and openpyxl for donation receipt processing.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/defaults")
def app_defaults():
    return {
        "project_root": str(PROJECT_ROOT),
        "receipt_folder_path": str(PROJECT_ROOT / "Receipt"),
        "excel_file_path": str(PROJECT_ROOT / "Receipt.xlsx"),
    }


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "engines": ["OpenCV", "RapidOCR", "openpyxl", "GoogleDrive"],
        "google_drive_configured": is_google_drive_configured(),
        "models": pipeline.status(),
    }


@app.get("/api/pick-folder")
def pick_folder(initial_dir: str = Query(default="", description="Optional initial folder to open")):
    start_dir = initial_dir.strip() if initial_dir and Path(initial_dir.strip()).is_dir() else str(PROJECT_ROOT)
    script = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "root.update()\n"
        "folder = filedialog.askdirectory(title='Select Receipt Images Folder', initialdir=sys.argv[1])\n"
        "root.destroy()\n"
        "print(folder or '')\n"
    )
    try:
        res = subprocess.run(
            [sys.executable, "-c", script, start_dir],
            capture_output=True,
            text=True,
            timeout=180,
        )
        chosen = (res.stdout or "").strip()
        if not chosen:
            return {"selected": False, "cancelled": True, "folder_path": ""}
        return {
            "selected": True,
            "cancelled": False,
            "folder_path": str(Path(chosen).resolve()),
        }
    except subprocess.TimeoutExpired:
        return {"selected": False, "cancelled": True, "folder_path": ""}
    except Exception as exc:
        logger.exception("Folder picker failed")
        raise HTTPException(status_code=500, detail=f"Could not open folder picker: {exc}")


@app.get("/api/list-images")
def list_images(folder_path: str = Query(..., description="Absolute folder path to inspect")):
    try:
        files = list_receipt_images(folder_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    return {
        "folder_path": str(Path(folder_path).resolve()),
        "count": len(files),
        "files": [{"filename": f.name, "image_path": str(f.resolve())} for f in files],
    }


@app.get("/api/image-preview")
def image_preview(path: str = Query(..., description="Absolute path to image file")):
    img_path = Path(path)
    if not img_path.exists() or not img_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    if img_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported image format")

    rot = pipeline.get_cached_rotation(str(img_path))
    if rot in (90, 180, 270):
        import cv2

        raw = pipeline.load_image_raw(str(img_path))
        rot_map = {
            90: cv2.ROTATE_90_CLOCKWISE,
            180: cv2.ROTATE_180,
            270: cv2.ROTATE_90_COUNTERCLOCKWISE,
        }
        rotated = cv2.rotate(raw, rot_map[rot])
        ok, buf = cv2.imencode(".jpg", rotated, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if ok:
            return Response(content=buf.tobytes(), media_type="image/jpeg")

    return FileResponse(str(img_path))


@app.get("/api/download-excel")
def download_excel(path: str = Query(..., description="Absolute path to Excel file")):
    xlsx_path = Path(path)
    if not xlsx_path.exists() or not xlsx_path.is_file():
        raise HTTPException(status_code=404, detail="Excel file not found")
    if xlsx_path.suffix.lower() != ".xlsx":
        raise HTTPException(status_code=400, detail="Only .xlsx files can be downloaded")
    return FileResponse(
        str(xlsx_path),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=xlsx_path.name,
    )


def _dispatch_export(
    records: List[ReceiptRecord],
    donation_book_date: str,
    book_number: str,
    excel_file_path: str,
    mode: str,
    export_target: str,
):
    clean_mode = "append" if mode == "append" else "replace"
    if export_target == "google_drive":
        return write_receipts_to_google_drive(
            records=records,
            donation_book_date=donation_book_date,
            book_number=book_number,
            mode=clean_mode,
        )
    if not excel_file_path.strip():
        raise ValueError("Local Excel file path is required when destination is Local Excel File.")
    return write_receipts_to_excel(
        records=records,
        donation_book_date=donation_book_date,
        book_number=book_number,
        excel_file_path=excel_file_path,
        mode=clean_mode,
    )


@app.post("/api/process-folder", response_model=ProcessResponse)
def process_folder(req: ProcessFolderRequest):
    try:
        image_files = list_receipt_images(req.receipt_folder_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if not image_files:
        raise HTTPException(
            status_code=400,
            detail=f"No supported receipt images found in '{req.receipt_folder_path}'.",
        )

    display_date = normalize_display_date(req.donation_book_date)
    records: List[ReceiptRecord] = []

    for idx, img_file in enumerate(image_files, start=1):
        logger.info("Processing receipt %d/%d: %s", idx, len(image_files), img_file.name)
        try:
            rec = pipeline.process_receipt(
                image_path=str(img_file),
                fallback_date=display_date,
                sr_no=idx,
            )
            records.append(rec)
        except Exception as exc:
            logger.exception("Failed processing %s", img_file)
            records.append(
                ReceiptRecord(
                    sr_no=idx,
                    filename=img_file.name,
                    image_path=str(img_file.resolve()),
                    date=display_date,
                    date_source="fallback",
                    warnings=[f"OCR error: {exc}"],
                )
            )

    exported = False
    export_message = None
    saved_as_copy = False
    actual_excel_path = "" if req.export_target == "google_drive" else req.excel_file_path

    if req.auto_export:
        try:
            actual_excel_path, _, saved_as_copy, export_message = _dispatch_export(
                records=records,
                donation_book_date=display_date,
                book_number=req.book_number,
                excel_file_path=req.excel_file_path,
                mode=req.export_mode,
                export_target=req.export_target,
            )
            exported = True
        except Exception as exc:
            logger.exception("Auto-export failed")
            raise HTTPException(status_code=500, detail=str(exc))

    return ProcessResponse(
        records=records,
        total_processed=len(records),
        donation_book_date=display_date,
        book_number=req.book_number,
        excel_file_path="" if req.export_target == "google_drive" else req.excel_file_path,
        export_target=req.export_target,
        exported=exported,
        export_message=export_message,
        saved_as_copy=saved_as_copy,
        actual_excel_path=actual_excel_path,
    )


@app.post("/api/process-uploads", response_model=ProcessResponse)
async def process_uploads(
    files: List[UploadFile] = File(...),
    donation_book_date: str = Form(...),
    book_number: str = Form(default=""),
    excel_file_path: str = Form(default=""),
    auto_export: bool = Form(default=False),
    export_mode: str = Form(default="append"),
    export_target: str = Form(default="local"),
):
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    clean_target = "google_drive" if export_target == "google_drive" else "local"
    display_date = normalize_display_date(donation_book_date)
    temp_dir = Path(tempfile.mkdtemp(prefix="jalaram_receipts_"))
    records: List[ReceiptRecord] = []

    for idx, uf in enumerate(files, start=1):
        suffix = Path(uf.filename or f"receipt_{idx}.jpg").suffix.lower() or ".jpg"
        saved_path = temp_dir / f"{idx:03d}_{Path(uf.filename or 'receipt').name}"
        if saved_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            saved_path = saved_path.with_suffix(suffix)
        with saved_path.open("wb") as out:
            shutil.copyfileobj(uf.file, out)

        rec = pipeline.process_receipt(
            image_path=str(saved_path),
            fallback_date=display_date,
            sr_no=idx,
        )
        rec.filename = uf.filename or saved_path.name
        records.append(rec)

    exported = False
    export_message = None
    saved_as_copy = False
    actual_excel_path = "" if clean_target == "google_drive" else excel_file_path

    if auto_export:
        try:
            actual_excel_path, _, saved_as_copy, export_message = _dispatch_export(
                records=records,
                donation_book_date=display_date,
                book_number=book_number,
                excel_file_path=excel_file_path,
                mode=export_mode,
                export_target=clean_target,
            )
            exported = True
        except Exception as exc:
            logger.exception("Auto-export failed")
            raise HTTPException(status_code=500, detail=str(exc))

    return ProcessResponse(
        records=records,
        total_processed=len(records),
        donation_book_date=display_date,
        book_number=book_number,
        excel_file_path="" if clean_target == "google_drive" else excel_file_path,
        export_target=clean_target,
        exported=exported,
        export_message=export_message,
        saved_as_copy=saved_as_copy,
        actual_excel_path=actual_excel_path,
    )


@app.post("/api/export-excel", response_model=ExportExcelResponse)
def export_excel(req: ExportExcelRequest):
    if not req.records:
        raise HTTPException(status_code=400, detail="No receipt records provided to export.")

    try:
        actual_path, rows_written, saved_as_copy, msg = _dispatch_export(
            records=req.records,
            donation_book_date=req.donation_book_date,
            book_number=req.book_number,
            excel_file_path=req.excel_file_path,
            mode=req.mode,
            export_target=req.export_target,
        )
        return ExportExcelResponse(
            success=True,
            excel_file_path=actual_path,
            export_target=req.export_target,
            rows_written=rows_written,
            message=msg,
            saved_as_copy=saved_as_copy,
        )
    except Exception as exc:
        logger.exception("Failed exporting receipts")
        raise HTTPException(status_code=500, detail=f"Export failed: {exc}")
