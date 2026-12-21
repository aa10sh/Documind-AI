import type {
  DocumentDeleteResponse,
  DocumentItem,
  DocumentSummaryResponse,
  DocumentUploadResponse,
  WorkspaceUsage,
} from "../types/document";
import { apiDownloadBlob, apiRequest } from "./client";

export async function listDocuments(): Promise<DocumentItem[]> {
  const data = await apiRequest<{ documents: DocumentItem[] }>("/documents");
  return data.documents;
}

export async function uploadDocument(
  file: File,
  processNow = true,
): Promise<DocumentUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  return apiRequest<DocumentUploadResponse>(
    `/documents?process_now=${processNow ? "true" : "false"}`,
    {
      method: "POST",
      body: form,
      timeoutMs: 120000,
    },
  );
}

export async function retryDocument(documentId: string): Promise<DocumentItem> {
  return apiRequest<DocumentItem>(`/documents/${documentId}/retry`, {
    method: "POST",
    timeoutMs: 120000,
  });
}

export async function summarizeDocument(
  documentId: string,
  forceRefresh = false,
): Promise<DocumentSummaryResponse> {
  return apiRequest<DocumentSummaryResponse>(
    `/documents/${documentId}/summarize?force_refresh=${forceRefresh ? "true" : "false"}`,
    {
      method: "POST",
      timeoutMs: 120000,
    },
  );
}

export async function deleteDocument(
  documentId: string,
): Promise<DocumentDeleteResponse> {
  return apiRequest<DocumentDeleteResponse>(`/documents/${documentId}`, {
    method: "DELETE",
  });
}

export async function downloadDocument(documentId: string): Promise<void> {
  const { blob, filename } = await apiDownloadBlob(`/documents/${documentId}/download`);
  const url = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function fetchWorkspaceUsage(): Promise<WorkspaceUsage> {
  return apiRequest<WorkspaceUsage>("/workspace/usage");
}
