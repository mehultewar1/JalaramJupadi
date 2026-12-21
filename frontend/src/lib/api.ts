import type {
  AppDefaults,
  ExportExcelRequest,
  ExportExcelResponse,
  FolderPreviewResponse,
  HealthResponse,
  ProcessFolderRequest,
  ProcessResponse,
} from "../types/receipt";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8001";

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) detail = String(data.detail);
    } catch {
      // ignore json parse failure
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export async function getDefaults(): Promise<AppDefaults> {
  const res = await fetch(`${API_BASE_URL}/api/defaults`, { cache: "no-store" });
  return handleResponse<AppDefaults>(res);
}

export async function checkHealth(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE_URL}/api/health`, { cache: "no-store" });
  return handleResponse<HealthResponse>(res);
}

export async function pickFolder(
  initialDir?: string
): Promise<{ selected: boolean; cancelled: boolean; folder_path: string }> {
  const query = initialDir
    ? `?initial_dir=${encodeURIComponent(initialDir)}`
    : "";
  const res = await fetch(`${API_BASE_URL}/api/pick-folder${query}`, {
    cache: "no-store",
  });
  return handleResponse<{
    selected: boolean;
    cancelled: boolean;
    folder_path: string;
  }>(res);
}

export async function listFolderImages(
  folderPath: string
): Promise<FolderPreviewResponse> {
  const url = `${API_BASE_URL}/api/list-images?folder_path=${encodeURIComponent(
    folderPath
  )}`;
  const res = await fetch(url, { cache: "no-store" });
  return handleResponse<FolderPreviewResponse>(res);
}

export async function processFolder(
  payload: ProcessFolderRequest
): Promise<ProcessResponse> {
  const res = await fetch(`${API_BASE_URL}/api/process-folder`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleResponse<ProcessResponse>(res);
}

export async function processUploads(
  formData: FormData
): Promise<ProcessResponse> {
  const res = await fetch(`${API_BASE_URL}/api/process-uploads`, {
    method: "POST",
    body: formData,
  });
  return handleResponse<ProcessResponse>(res);
}

export async function exportToExcel(
  payload: ExportExcelRequest
): Promise<ExportExcelResponse> {
  const res = await fetch(`${API_BASE_URL}/api/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleResponse<ExportExcelResponse>(res);
}

export function getImagePreviewUrl(imagePath: string): string {
  return `${API_BASE_URL}/api/image-preview?path=${encodeURIComponent(
    imagePath
  )}`;
}

export function getExcelDownloadUrl(excelPath: string): string {
  return `${API_BASE_URL}/api/download-excel?path=${encodeURIComponent(
    excelPath
  )}`;
}
