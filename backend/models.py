from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class ReceiptRecord(BaseModel):
    sr_no: int = 1
    filename: str
    image_path: str
    receipt_no: str = ""
    name: str = ""
    amount: Optional[float] = None
    amount_raw: str = ""
    mode_of_payment: str = ""
    date: str = ""
    date_source: Literal["receipt", "fallback"] = "receipt"
    tax_relief: Literal["Y", "N"] = "N"
    confidence: Dict[str, float] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)
    raw_ocr_summary: Dict[str, str] = Field(default_factory=dict)


ExportTarget = Literal["local", "google_drive"]


class ProcessFolderRequest(BaseModel):
    receipt_folder_path: str = Field(..., description="Absolute path to folder containing receipt images")
    donation_book_date: str = Field(..., description="Donation Book Record Date (DD/MM/YYYY or YYYY-MM-DD)")
    book_number: str = Field(default="", description="Donation Book Number")
    excel_file_path: str = Field(default="", description="Absolute path to target Excel (.xlsx) file")
    auto_export: bool = Field(default=False, description="Whether to immediately write extracted rows to Excel")
    export_mode: Literal["replace", "append"] = Field(default="append")
    export_target: ExportTarget = Field(default="local")


class ProcessResponse(BaseModel):
    records: List[ReceiptRecord]
    total_processed: int
    donation_book_date: str
    book_number: str
    excel_file_path: str
    export_target: ExportTarget = "local"
    exported: bool = False
    export_message: Optional[str] = None
    saved_as_copy: bool = False
    actual_excel_path: Optional[str] = None


class ExportExcelRequest(BaseModel):
    records: List[ReceiptRecord]
    donation_book_date: str
    book_number: str = ""
    excel_file_path: str = ""
    mode: Literal["replace", "append"] = "append"
    export_target: ExportTarget = "local"


class ExportExcelResponse(BaseModel):
    success: bool
    excel_file_path: str
    export_target: ExportTarget = "local"
    rows_written: int
    message: str
    saved_as_copy: bool = False
