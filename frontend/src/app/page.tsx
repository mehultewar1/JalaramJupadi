"use client";

import React, { useEffect, useMemo, useState } from "react";
import ZoomableReceiptImage from "../components/ZoomableReceiptImage";
import {
  checkHealth,
  exportToExcel,
  getDefaults,
  getExcelDownloadUrl,
  getImagePreviewUrl,
  listFolderImages,
  pickFolder,
  processFolder,
  processUploads,
} from "../lib/api";
import type {
  ExportTarget,
  FolderPreviewResponse,
  HealthResponse,
  ModeOfPayment,
  ReceiptRecord,
} from "../types/receipt";

const PAYMENT_MODES: ModeOfPayment[] = [
  "",
  "Cash",
  "Cheque",
  "Credit Card",
  "Bank Transfer",
];

function getTodayIso(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export default function HomePage() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  // Input form state
  const [inputMode, setInputMode] = useState<"folder" | "upload">("folder");
  const [receiptFolderPath, setReceiptFolderPath] = useState("");
  const [uploadedFiles, setUploadedFiles] = useState<File[]>([]);
  const [donationBookDate, setDonationBookDate] = useState("");
  const [bookNumber, setBookNumber] = useState("");
  const [excelFilePath, setExcelFilePath] = useState("");
  const [exportTarget, setExportTarget] = useState<ExportTarget>("local");
  const [exportMode, setExportMode] = useState<"replace" | "append">("append");
  const [autoExport, setAutoExport] = useState(false);

  // Scan preview state
  const [folderPreview, setFolderPreview] =
    useState<FolderPreviewResponse | null>(null);
  const [scanningFolder, setScanningFolder] = useState(false);
  const [pickingFolder, setPickingFolder] = useState(false);

  // Processing & results state
  const [processing, setProcessing] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [savedExcelPath, setSavedExcelPath] = useState<string | null>(null);
  const [records, setRecords] = useState<ReceiptRecord[]>([]);
  const [reviewIndex, setReviewIndex] = useState<number | null>(null);
  const [confirmedIndices, setConfirmedIndices] = useState<number[]>([]);
  const [lightboxRecord, setLightboxRecord] = useState<ReceiptRecord | null>(
    null
  );

  useEffect(() => {
    setDonationBookDate((prev) => prev || getTodayIso());
    let active = true;
    getDefaults()
      .then((defaults) => {
        if (!active) return;
        setReceiptFolderPath((prev) => prev || defaults.receipt_folder_path);
        setExcelFilePath((prev) => prev || defaults.excel_file_path);
      })
      .catch(() => {
        // The form stays editable if the API is not up yet.
      });
    checkHealth()
      .then((res) => {
        if (active) {
          setHealth(res);
          setHealthError(null);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setHealth(null);
          setHealthError(
            err instanceof Error ? err.message : "Backend unreachable"
          );
        }
      });
    return () => {
      active = false;
    };
  }, []);

  const stats = useMemo(() => {
    const totalAmount = records.reduce(
      (acc, r) => acc + (typeof r.amount === "number" ? r.amount : 0),
      0
    );
    const taxReliefCount = records.filter((r) => r.tax_relief === "Y").length;
    const byMode: Record<string, number> = {};
    for (const r of records) {
      const m = r.mode_of_payment || "Unspecified";
      byMode[m] = (byMode[m] || 0) + 1;
    }
    return { totalAmount, taxReliefCount, byMode };
  }, [records]);

  async function handleBrowseFolder() {
    setError(null);
    setPickingFolder(true);
    try {
      const picked = await pickFolder(receiptFolderPath.trim() || undefined);
      if (picked.selected && picked.folder_path) {
        setReceiptFolderPath(picked.folder_path);
        setScanningFolder(true);
        try {
          const preview = await listFolderImages(picked.folder_path);
          setFolderPreview(preview);
        } catch (scanErr: unknown) {
          setFolderPreview(null);
          setError(
            scanErr instanceof Error
              ? scanErr.message
              : "Could not scan selected folder"
          );
        } finally {
          setScanningFolder(false);
        }
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Could not open folder selector"
      );
    } finally {
      setPickingFolder(false);
    }
  }

  async function handleScanFolder() {
    setError(null);
    setScanningFolder(true);
    try {
      const res = await listFolderImages(receiptFolderPath.trim());
      setFolderPreview(res);
    } catch (err: unknown) {
      setFolderPreview(null);
      setError(
        err instanceof Error ? err.message : "Could not scan receipt folder"
      );
    } finally {
      setScanningFolder(false);
    }
  }

  async function handleProcess(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setProcessing(true);

    try {
      if (inputMode === "folder") {
        const res = await processFolder({
          receipt_folder_path: receiptFolderPath.trim(),
          donation_book_date: donationBookDate,
          book_number: bookNumber.trim(),
          excel_file_path: exportTarget === "local" ? excelFilePath.trim() : "",
          auto_export: autoExport,
          export_mode: exportMode,
          export_target: exportTarget,
        });
        setRecords(res.records);
        setConfirmedIndices([]);
        if (res.exported && res.export_message) {
          setReviewIndex(null);
          setSuccessMsg(res.export_message);
          setSavedExcelPath(
            res.export_target === "local"
              ? res.actual_excel_path || res.excel_file_path
              : null
          );
        } else {
          setReviewIndex(res.records.length > 0 ? 0 : null);
          setSuccessMsg(
            `Processed ${res.total_processed} receipt(s). Please confirm each receipt below before updating ${
              exportTarget === "google_drive" ? "Google Drive" : "Excel"
            }.`
          );
        }
      } else {
        if (uploadedFiles.length === 0) {
          throw new Error("Please select at least one receipt image to upload.");
        }
        const fd = new FormData();
        for (const f of uploadedFiles) {
          fd.append("files", f);
        }
        fd.append("donation_book_date", donationBookDate);
        fd.append("book_number", bookNumber.trim());
        fd.append(
          "excel_file_path",
          exportTarget === "local" ? excelFilePath.trim() : ""
        );
        fd.append("auto_export", String(autoExport));
        fd.append("export_mode", exportMode);
        fd.append("export_target", exportTarget);

        const res = await processUploads(fd);
        setRecords(res.records);
        setConfirmedIndices([]);
        if (res.exported && res.export_message) {
          setReviewIndex(null);
          setSuccessMsg(res.export_message);
          setSavedExcelPath(
            res.export_target === "local"
              ? res.actual_excel_path || res.excel_file_path
              : null
          );
        } else {
          setReviewIndex(res.records.length > 0 ? 0 : null);
          setSuccessMsg(
            `Processed ${res.total_processed} uploaded receipt(s). Please confirm each receipt below before updating ${
              exportTarget === "google_drive" ? "Google Drive" : "Excel"
            }.`
          );
        }
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "OCR processing failed."
      );
    } finally {
      setProcessing(false);
    }
  }

  async function handleExportExcel() {
    if (records.length === 0) return;
    setError(null);
    setSuccessMsg(null);
    setExporting(true);
    try {
      const res = await exportToExcel({
        records,
        donation_book_date: donationBookDate,
        book_number: bookNumber.trim(),
        excel_file_path: exportTarget === "local" ? excelFilePath.trim() : "",
        mode: exportMode,
        export_target: exportTarget,
      });
      setSuccessMsg(res.message);
      setSavedExcelPath(
        res.export_target === "local" ? res.excel_file_path : null
      );
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : exportTarget === "google_drive"
          ? "Failed to update Google Drive workbook."
          : "Failed to write to Excel file."
      );
    } finally {
      setExporting(false);
    }
  }

  function updateRecord<K extends keyof ReceiptRecord>(
    index: number,
    field: K,
    value: ReceiptRecord[K]
  ) {
    setRecords((prev) =>
      prev.map((rec, i) => (i === index ? { ...rec, [field]: value } : rec))
    );
  }

  function handleConfirmCurrent(exportAfter = false) {
    if (reviewIndex === null) return;
    setConfirmedIndices((prev) =>
      prev.includes(reviewIndex) ? prev : [...prev, reviewIndex]
    );
    if (exportAfter) {
      setReviewIndex(null);
      void handleExportExcel();
      return;
    }
    if (reviewIndex + 1 < records.length) {
      setReviewIndex(reviewIndex + 1);
    } else {
      setReviewIndex(null);
    }
  }

  function removeRecord(index: number) {
    setRecords((prev) =>
      prev
        .filter((_, i) => i !== index)
        .map((rec, i) => ({ ...rec, sr_no: i + 1 }))
    );
  }

  return (
    <div
      className="min-h-screen bg-cover bg-center bg-fixed bg-no-repeat"
      style={{ backgroundImage: "url('/image.jpeg')" }}
    >
      <div className="min-h-screen bg-amber-50/75 backdrop-blur-[1px]">
      {/* Top Header */}
      <header className="border-b border-amber-200/80 bg-white/85 backdrop-blur-sm">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-4">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/image.jpeg"
              alt="Shree Jalaram Seva Trust - Jalaram Jupdi Hounslow"
              className="h-16 w-auto rounded-lg border border-amber-200 bg-white object-contain shadow-sm"
            />
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-amber-800">
                Shree Jalaram Seva Trust • Hounslow
              </p>
              <h1 className="text-2xl font-bold tracking-tight text-slate-900">
                Donation Receipt Processing
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {health ? (
              <span className="inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800">
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                Connected
              </span>
            ) : (
              <span className="inline-flex items-center gap-2 rounded-full border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700">
                <span className="h-2 w-2 rounded-full bg-rose-500" />
                {healthError ? "Service offline" : "Connecting..."}
              </span>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">
        <div className="flex flex-col items-start gap-6 lg:flex-row">
          {/* Left Portrait Card - Always Clearly Visible */}
          <aside className="w-full shrink-0 lg:sticky lg:top-6 lg:w-64">
            <div className="overflow-hidden rounded-xl border-2 border-amber-300 bg-white/95 p-3 shadow-md">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/bapa.jpg"
                alt="Shree Jalaram Bapa"
                className="w-full rounded-lg object-contain"
              />
              <div className="mt-2.5 text-center">
                <p className="text-sm font-bold text-amber-900">
                  Jai Jalaram
                </p>
                <p className="text-xs text-slate-600">
                  Jalaram Jupdi • Hounslow
                </p>
              </div>
            </div>
          </aside>

          {/* Right Main Content */}
          <div className="min-w-0 flex-1 space-y-6">
        {/* Input Form Card */}
        <section className="rounded-xl border border-slate-200 bg-white/95 p-6 shadow-sm">
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">
                1. Receipt Batch &amp; Donation Book Configuration
              </h2>
              <p className="text-sm text-slate-500">
                Specify the receipt images folder (or upload images), book
                record date, book number, and target Excel file path.
              </p>
            </div>

            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-1 text-xs font-medium">
              <button
                type="button"
                onClick={() => setInputMode("folder")}
                className={`rounded-md px-3 py-1.5 transition ${
                  inputMode === "folder"
                    ? "bg-white text-slate-900 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Folder Path
              </button>
              <button
                type="button"
                onClick={() => setInputMode("upload")}
                className={`rounded-md px-3 py-1.5 transition ${
                  inputMode === "upload"
                    ? "bg-white text-slate-900 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Upload Images
              </button>
            </div>
          </div>

          <form onSubmit={handleProcess} className="space-y-5">
            <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
              {/* Receipt Images Source */}
              <div className="md:col-span-2">
                {inputMode === "folder" ? (
                  <div>
                    <label
                      htmlFor="receiptFolderPath"
                      className="mb-1.5 block text-sm font-medium text-slate-700"
                    >
                      Receipt Images Folder Path
                    </label>
                    <div className="flex gap-2">
                      <input
                        id="receiptFolderPath"
                        type="text"
                        required
                        value={receiptFolderPath}
                        onChange={(e) => setReceiptFolderPath(e.target.value)}
                        placeholder="Receipt images folder"
                        className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                      />
                      <button
                        type="button"
                        onClick={handleBrowseFolder}
                        disabled={pickingFolder}
                        className="shrink-0 rounded-lg border border-amber-300 bg-amber-50 px-4 py-2 text-sm font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                      >
                        {pickingFolder ? "Opening..." : "Select Folder"}
                      </button>
                      <button
                        type="button"
                        onClick={handleScanFolder}
                        disabled={scanningFolder || !receiptFolderPath.trim()}
                        className="shrink-0 rounded-lg border border-slate-300 bg-slate-50 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                      >
                        {scanningFolder ? "Scanning..." : "Scan Folder"}
                      </button>
                    </div>
                    {folderPreview && (
                      <p className="mt-1.5 text-xs text-emerald-700">
                        Found <strong>{folderPreview.count}</strong> receipt
                        image(s):{" "}
                        {folderPreview.files
                          .slice(0, 8)
                          .map((f) => f.filename)
                          .join(", ")}
                        {folderPreview.count > 8 ? " ..." : ""}
                      </p>
                    )}
                  </div>
                ) : (
                  <div>
                    <label
                      htmlFor="receiptUpload"
                      className="mb-1.5 block text-sm font-medium text-slate-700"
                    >
                      Select Receipt Images (.jpg, .jpeg, .png)
                    </label>
                    <input
                      id="receiptUpload"
                      type="file"
                      multiple
                      accept="image/*"
                      onChange={(e) =>
                        setUploadedFiles(Array.from(e.target.files || []))
                      }
                      className="block w-full rounded-lg border border-dashed border-slate-300 bg-slate-50 p-3 text-sm text-slate-700 file:mr-4 file:rounded-md file:border-0 file:bg-amber-600 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-amber-700"
                    />
                    {uploadedFiles.length > 0 && (
                      <p className="mt-1.5 text-xs text-emerald-700">
                        Selected {uploadedFiles.length} file(s):{" "}
                        {uploadedFiles.map((f) => f.name).join(", ")}
                      </p>
                    )}
                  </div>
                )}
              </div>

              {/* Donation Book Record Date */}
              <div>
                <label
                  htmlFor="donationBookDate"
                  className="mb-1.5 block text-sm font-medium text-slate-700"
                >
                  Donation Book Record Date
                </label>
                <input
                  id="donationBookDate"
                  type="date"
                  required
                  value={donationBookDate}
                  onChange={(e) => setDonationBookDate(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                />
                <p className="mt-1 text-xs text-slate-500">
                  Populates Excel Row 1 and serves as fallback if a receipt date
                  is blank.
                </p>
              </div>

              {/* Book Number */}
              <div>
                <label
                  htmlFor="bookNumber"
                  className="mb-1.5 block text-sm font-medium text-slate-700"
                >
                  Book Number
                </label>
                <input
                  id="bookNumber"
                  type="text"
                  value={bookNumber}
                  onChange={(e) => setBookNumber(e.target.value)}
                  placeholder="e.g. 44"
                  className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                />
                <p className="mt-1 text-xs text-slate-500">
                  Populates Excel Row 2 (BOOK NUMBER).
                </p>
              </div>

              {/* Save Destination: Local Excel File vs Google Drive */}
              <div className="md:col-span-2 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="block text-sm font-medium text-slate-700">
                    Save Destination
                  </label>
                  <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-1 text-xs font-medium">
                    <button
                      type="button"
                      onClick={() => setExportTarget("local")}
                      className={`rounded-md px-3 py-1.5 transition ${
                        exportTarget === "local"
                          ? "bg-white text-slate-900 shadow-sm"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      Local Excel File (.xlsx)
                    </button>
                    <button
                      type="button"
                      onClick={() => setExportTarget("google_drive")}
                      className={`rounded-md px-3 py-1.5 transition ${
                        exportTarget === "google_drive"
                          ? "bg-white text-slate-900 shadow-sm"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      Update in Google Drive
                    </button>
                  </div>
                </div>

                {exportTarget === "local" ? (
                  <div>
                    <label
                      htmlFor="excelFilePath"
                      className="mb-1.5 block text-xs font-medium text-slate-600"
                    >
                      Target Local Excel File Path (.xlsx)
                    </label>
                    <input
                      id="excelFilePath"
                      type="text"
                      required
                      value={excelFilePath}
                      onChange={(e) => setExcelFilePath(e.target.value)}
                      placeholder="Excel workbook (.xlsx)"
                      className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                    />
                  </div>
                ) : (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-900">
                    <p className="font-semibold">
                      Direct Google Drive Update Selected
                    </p>
                    <p className="mt-0.5 text-emerald-800">
                      Receipts will be written directly to the secured Trust
                      workbook on Google Drive. The file location is stored
                      privately on the server and never exposed in the browser.
                    </p>
                  </div>
                )}
              </div>
            </div>

            {/* Export Options + Submit */}
            <div className="flex flex-wrap items-center justify-between gap-4 border-t border-slate-100 pt-4">
              <div className="flex flex-wrap items-center gap-5 text-sm text-slate-700">
                <label className="inline-flex items-center gap-2">
                  <span className="font-medium">Excel Write Mode:</span>
                  <select
                    value={exportMode}
                    onChange={(e) =>
                      setExportMode(e.target.value as "replace" | "append")
                    }
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-sm focus:border-amber-500 focus:outline-none"
                  >
                    <option value="append">Append to existing rows</option>
                    <option value="replace">Replace rows (fresh book)</option>
                  </select>
                </label>

                <label className="inline-flex cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    checked={autoExport}
                    onChange={(e) => setAutoExport(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-amber-600 focus:ring-amber-500"
                  />
                  <span>
                    {exportTarget === "google_drive"
                      ? "Auto-update Google Drive immediately"
                      : "Auto-write to Excel immediately"}
                  </span>
                </label>
              </div>

              <button
                type="submit"
                disabled={processing}
                className="inline-flex items-center gap-2 rounded-lg bg-amber-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {processing ? (
                  <>
                    <span className="h-4 w-4 animate-spin rounded-full border-2 border-white border-t-transparent" />
                    Reading receipts...
                  </>
                ) : (
                  "Process Receipts"
                )}
              </button>
            </div>
          </form>
        </section>

        {/* Alerts */}
        {error && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            <strong>Error:</strong> {error}
          </div>
        )}
        {successMsg && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
            <span>{successMsg}</span>
            {savedExcelPath && (
              <a
                href={getExcelDownloadUrl(savedExcelPath)}
                className="rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800"
              >
                Download Excel (.xlsx)
              </a>
            )}
          </div>
        )}

        {/* Results Section */}
        {records.length > 0 && (
          <section className="space-y-4">
            {/* Summary KPIs */}
            <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">
                  Receipts Processed
                </p>
                <p className="mt-1 text-2xl font-bold text-slate-900">
                  {records.length}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">
                  Total Donation (GBP)
                </p>
                <p className="mt-1 text-2xl font-bold text-emerald-700">
                  £{stats.totalAmount.toFixed(2)}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">
                  Gift Aid / Tax Relief (Y)
                </p>
                <p className="mt-1 text-2xl font-bold text-amber-700">
                  {stats.taxReliefCount} / {records.length}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <p className="text-xs font-medium uppercase text-slate-500">
                  Payment Modes
                </p>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {Object.entries(stats.byMode).map(([mode, count]) => (
                    <span
                      key={mode}
                      className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700"
                    >
                      {mode}: {count}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            {/* One-by-One Receipt Confirmation View */}
            {reviewIndex !== null && records[reviewIndex] && (
              <div className="overflow-hidden rounded-xl border-2 border-amber-300 bg-white shadow-md">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-6 py-3.5">
                  <div>
                    <h2 className="text-base font-bold text-slate-900">
                      Confirm Receipt {reviewIndex + 1} of {records.length} —{" "}
                      {records[reviewIndex].filename}
                    </h2>
                    <p className="text-xs text-slate-600">
                      Compare the receipt image with the values below. Edit any
                      field if needed, then click Confirm.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="rounded-full bg-emerald-100 px-3 py-1 text-xs font-semibold text-emerald-800">
                      Confirmed {confirmedIndices.length} / {records.length}
                    </span>
                    <button
                      type="button"
                      onClick={() => setReviewIndex(null)}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Hide Step-by-Step
                    </button>
                  </div>
                </div>

                {/* Quick Jump Pills */}
                <div className="flex flex-wrap gap-1.5 border-b border-slate-100 bg-slate-50 px-6 py-2">
                  {records.map((r, i) => {
                    const isConfirmed = confirmedIndices.includes(i);
                    const isCurrent = i === reviewIndex;
                    return (
                      <button
                        key={`pill-${r.filename}-${i}`}
                        type="button"
                        onClick={() => setReviewIndex(i)}
                        className={`rounded-full px-2.5 py-0.5 text-xs font-medium transition ${
                          isCurrent
                            ? "bg-amber-600 text-white"
                            : isConfirmed
                            ? "bg-emerald-100 text-emerald-800 hover:bg-emerald-200"
                            : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                        }`}
                      >
                        #{i + 1} {isConfirmed ? "✓" : ""}
                      </button>
                    );
                  })}
                </div>

                <div className="grid grid-cols-1 gap-6 p-6 lg:grid-cols-12">
                  {/* Left: Large Receipt Image with Magnifier & Zoom */}
                  <div className="lg:col-span-7">
                    <ZoomableReceiptImage
                      src={getImagePreviewUrl(records[reviewIndex].image_path)}
                      alt={records[reviewIndex].filename}
                      defaultMagnifier={true}
                    />
                  </div>

                  {/* Right: Editable Excel Fields */}
                  <div className="flex flex-col justify-between space-y-4 lg:col-span-5">
                    <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                      <div>
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Receipt No
                        </label>
                        <input
                          type="text"
                          value={records[reviewIndex].receipt_no}
                          onChange={(e) =>
                            updateRecord(
                              reviewIndex,
                              "receipt_no",
                              e.target.value
                            )
                          }
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Date
                        </label>
                        <input
                          type="text"
                          value={records[reviewIndex].date}
                          onChange={(e) =>
                            updateRecord(reviewIndex, "date", e.target.value)
                          }
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                        />
                      </div>

                      <div className="sm:col-span-2">
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Name (Acknowledged with thanks from)
                        </label>
                        <input
                          type="text"
                          value={records[reviewIndex].name}
                          onChange={(e) =>
                            updateRecord(reviewIndex, "name", e.target.value)
                          }
                          placeholder="Enter donor name"
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Amount (GBP)
                        </label>
                        <input
                          type="number"
                          step="0.01"
                          value={records[reviewIndex].amount ?? ""}
                          onChange={(e) =>
                            updateRecord(
                              reviewIndex,
                              "amount",
                              e.target.value === ""
                                ? null
                                : parseFloat(e.target.value)
                            )
                          }
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Mode of Payment
                        </label>
                        <select
                          value={records[reviewIndex].mode_of_payment}
                          onChange={(e) =>
                            updateRecord(
                              reviewIndex,
                              "mode_of_payment",
                              e.target.value as ModeOfPayment
                            )
                          }
                          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200"
                        >
                          {PAYMENT_MODES.map((m) => (
                            <option key={m || "empty"} value={m}>
                              {m || "-- Select --"}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="sm:col-span-2">
                        <label className="mb-1 block text-xs font-semibold uppercase text-slate-600">
                          Tax Relief (Gift Aid Box Ticked)
                        </label>
                        <div className="flex gap-2">
                          {(["Y", "N"] as const).map((opt) => (
                            <button
                              key={opt}
                              type="button"
                              onClick={() =>
                                updateRecord(reviewIndex, "tax_relief", opt)
                              }
                              className={`flex-1 rounded-lg border px-4 py-2 text-sm font-semibold transition ${
                                records[reviewIndex].tax_relief === opt
                                  ? opt === "Y"
                                    ? "border-emerald-600 bg-emerald-600 text-white"
                                    : "border-slate-700 bg-slate-700 text-white"
                                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                              }`}
                            >
                              {opt === "Y" ? "Y (Yes)" : "N (No)"}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>

                    {/* Step Navigation & Confirm Buttons */}
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4">
                      <button
                        type="button"
                        onClick={() =>
                          setReviewIndex(Math.max(0, reviewIndex - 1))
                        }
                        disabled={reviewIndex === 0}
                        className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                      >
                        ← Previous
                      </button>

                      <div className="flex items-center gap-2">
                        {reviewIndex + 1 < records.length ? (
                          <button
                            type="button"
                            onClick={() => handleConfirmCurrent(false)}
                            className="rounded-lg bg-emerald-600 px-5 py-2 text-sm font-semibold text-white shadow-sm hover:bg-emerald-700"
                          >
                            Confirm &amp; Next →
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              onClick={() => handleConfirmCurrent(false)}
                              className="rounded-lg border border-emerald-600 bg-white px-4 py-2 text-sm font-semibold text-emerald-700 hover:bg-emerald-50"
                            >
                              Confirm Only
                            </button>
                            <button
                              type="button"
                              onClick={() => handleConfirmCurrent(true)}
                              disabled={exporting}
                              className="rounded-lg bg-emerald-600 px-5 py-2 text-sm font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-60"
                            >
                              {exporting
                                ? exportTarget === "google_drive"
                                  ? "Updating Google Drive..."
                                  : "Writing Excel..."
                                : exportTarget === "google_drive"
                                ? "Confirm & Update Google Drive"
                                : "Confirm & Write to Excel"}
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Editable Table */}
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-6 py-4">
                <div>
                  <h2 className="text-lg font-semibold text-slate-900">
                    2. Review &amp; Verify Extracted Receipts
                  </h2>
                  <p className="text-xs text-slate-500">
                    Click &quot;Validate One-by-One&quot; to check each receipt
                    side-by-side with its image, or edit directly in the table.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setReviewIndex(0)}
                    className="rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2 text-sm font-semibold text-amber-900 hover:bg-amber-100"
                  >
                    Validate One-by-One
                  </button>
                  <button
                    type="button"
                    onClick={handleExportExcel}
                    disabled={exporting}
                    className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-60"
                  >
                    {exporting
                      ? exportTarget === "google_drive"
                        ? "Updating Google Drive..."
                        : "Writing Excel..."
                      : exportTarget === "google_drive"
                      ? "Update Google Drive"
                      : "Write to Excel (.xlsx)"}
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                    <tr>
                      <th className="px-3 py-3 text-center">Sr.No</th>
                      <th className="px-3 py-3 text-left">Receipt</th>
                      <th className="px-3 py-3 text-left">Date</th>
                      <th className="px-3 py-3 text-left">Receipt No</th>
                      <th className="px-3 py-3 text-left">Mode of Payment</th>
                      <th className="px-3 py-3 text-right">Amount (GBP)</th>
                      <th className="px-3 py-3 text-center">Tax Relief</th>
                      <th className="px-3 py-3 text-left">Name</th>
                      <th className="px-3 py-3 text-center">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {records.map((rec, idx) => (
                      <tr
                        key={`${rec.filename}-${idx}`}
                        className="hover:bg-amber-50/30"
                      >
                        <td className="px-3 py-2.5 text-center font-medium text-slate-700">
                          {rec.sr_no}
                        </td>
                        <td className="px-3 py-2.5">
                          <button
                            type="button"
                            onClick={() => setLightboxRecord(rec)}
                            className="group flex items-center gap-2 text-left"
                            title="Click to inspect full receipt"
                          >
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img
                              src={getImagePreviewUrl(rec.image_path)}
                              alt={rec.filename}
                              className="h-10 w-16 rounded border border-slate-200 object-cover transition group-hover:scale-105"
                            />
                            <div>
                              <div className="text-xs font-medium text-slate-800">
                                {rec.filename}
                              </div>
                              {rec.warnings.length > 0 && (
                                <span
                                  className="text-[11px] text-amber-700"
                                  title={rec.warnings.join(" | ")}
                                >
                                  ⚠ {rec.warnings.length} note(s)
                                </span>
                              )}
                            </div>
                          </button>
                        </td>
                        <td className="px-3 py-2.5">
                          <input
                            type="text"
                            value={rec.date}
                            onChange={(e) =>
                              updateRecord(idx, "date", e.target.value)
                            }
                            className="w-28 rounded border border-slate-300 px-2 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          />
                          <div className="mt-0.5 text-[10px] text-slate-400">
                            {rec.date_source === "receipt"
                              ? "From receipt"
                              : "Fallback date"}
                          </div>
                        </td>
                        <td className="px-3 py-2.5">
                          <input
                            type="text"
                            value={rec.receipt_no}
                            onChange={(e) =>
                              updateRecord(idx, "receipt_no", e.target.value)
                            }
                            className="w-24 rounded border border-slate-300 px-2 py-1 font-mono text-xs focus:border-amber-500 focus:outline-none"
                          />
                        </td>
                        <td className="px-3 py-2.5">
                          <select
                            value={rec.mode_of_payment}
                            onChange={(e) =>
                              updateRecord(
                                idx,
                                "mode_of_payment",
                                e.target.value as ModeOfPayment
                              )
                            }
                            className="rounded border border-slate-300 bg-white px-2 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          >
                            {PAYMENT_MODES.map((m) => (
                              <option key={m || "empty"} value={m}>
                                {m || "-- Select --"}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <input
                            type="number"
                            step="0.01"
                            value={rec.amount ?? ""}
                            onChange={(e) =>
                              updateRecord(
                                idx,
                                "amount",
                                e.target.value === ""
                                  ? null
                                  : parseFloat(e.target.value)
                              )
                            }
                            className="w-24 rounded border border-slate-300 px-2 py-1 text-right font-mono text-xs focus:border-amber-500 focus:outline-none"
                          />
                        </td>
                        <td className="px-3 py-2.5 text-center">
                          <button
                            type="button"
                            onClick={() =>
                              updateRecord(
                                idx,
                                "tax_relief",
                                rec.tax_relief === "Y" ? "N" : "Y"
                              )
                            }
                            className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                              rec.tax_relief === "Y"
                                ? "bg-emerald-100 text-emerald-800 hover:bg-emerald-200"
                                : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                            }`}
                          >
                            {rec.tax_relief}
                          </button>
                        </td>
                        <td className="px-3 py-2.5">
                          <input
                            type="text"
                            value={rec.name}
                            onChange={(e) =>
                              updateRecord(idx, "name", e.target.value)
                            }
                            className="w-52 rounded border border-slate-300 px-2 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          />
                        </td>
                        <td className="px-3 py-2.5 text-center">
                          <button
                            type="button"
                            onClick={() => removeRecord(idx)}
                            className="text-xs text-rose-600 hover:underline"
                          >
                            Remove
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        )}
          </div>
        </div>
      </main>

      {/* Receipt Image Lightbox Modal */}
      {lightboxRecord && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
          onClick={() => setLightboxRecord(null)}
        >
          <div
            className="max-h-[90vh] w-full max-w-4xl overflow-auto rounded-xl bg-white p-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 flex items-center justify-between border-b border-slate-200 pb-2">
              <div>
                <h3 className="text-base font-semibold text-slate-900">
                  {lightboxRecord.filename} — Receipt #{lightboxRecord.receipt_no || "N/A"}
                </h3>
                <p className="text-xs text-slate-500">
                  {lightboxRecord.name || "(No name)"} • £
                  {lightboxRecord.amount?.toFixed(2) ?? "—"} •{" "}
                  {lightboxRecord.mode_of_payment || "Unspecified"} • Tax Relief:{" "}
                  {lightboxRecord.tax_relief}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setLightboxRecord(null)}
                className="rounded-md bg-slate-100 px-3 py-1 text-sm font-medium text-slate-700 hover:bg-slate-200"
              >
                Close
              </button>
            </div>
            <ZoomableReceiptImage
              src={getImagePreviewUrl(lightboxRecord.image_path)}
              alt={lightboxRecord.filename}
              defaultMagnifier={true}
            />
            {Object.keys(lightboxRecord.raw_ocr_summary).length > 0 && (
              <div className="mt-3 rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
                <p className="mb-1 font-semibold text-slate-700">
                  Raw OCR Debug Output:
                </p>
                <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
                  {Object.entries(lightboxRecord.raw_ocr_summary).map(
                    ([k, v]) => (
                      <div key={k}>
                        <span className="font-mono text-slate-500">{k}:</span>{" "}
                        <span className="text-slate-800">{v || "(empty)"}</span>
                      </div>
                    )
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
      </div>
    </div>
  );
}
