export type ModeOfPayment =
  | "Cash"
  | "Cheque"
  | "Credit Card"
  | "Bank Transfer"
  | "";

export interface ReceiptRecord {
  sr_no: number;
  filename: string;
  image_path: string;
  receipt_no: string;
  name: string;
  amount: number | null;
  amount_raw: string;
  mode_of_payment: ModeOfPayment;
  date: string;
  date_source: "receipt" | "fallback";
  tax_relief: "Y" | "N";
  confidence: Record<string, number>;
  warnings: string[];
  raw_ocr_summary: Record<string, string>;
}

export type ExportTarget = "local" | "google_drive";

export interface ProcessFolderRequest {
  receipt_folder_path: string;
  donation_book_date: string;
  book_number: string;
  excel_file_path: string;
  auto_export: boolean;
  export_mode: "replace" | "append";
  export_target: ExportTarget;
}

export interface ProcessResponse {
  records: ReceiptRecord[];
  total_processed: number;
  donation_book_date: string;
  book_number: string;
  excel_file_path: string;
  export_target: ExportTarget;
  exported: boolean;
  export_message: string | null;
  saved_as_copy: boolean;
  actual_excel_path: string | null;
}

export interface ExportExcelRequest {
  records: ReceiptRecord[];
  donation_book_date: string;
  book_number: string;
  excel_file_path: string;
  mode: "replace" | "append";
  export_target: ExportTarget;
}

export interface ExportExcelResponse {
  success: boolean;
  excel_file_path: string;
  export_target: ExportTarget;
  rows_written: number;
  message: string;
  saved_as_copy: boolean;
}

export interface AppDefaults {
  project_root: string;
  receipt_folder_path: string;
  excel_file_path: string;
}

export interface HealthResponse {
  status: string;
  engines: string[];
  google_drive_configured?: boolean;
  models: {
    paddle_loaded: boolean;
    trocr_loaded: boolean;
    trocr_device: string;
  };
}

export interface FolderPreviewResponse {
  folder_path: string;
  count: number;
  files: { filename: string; image_path: string }[];
}
