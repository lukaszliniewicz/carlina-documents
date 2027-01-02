import type {
  DocumentProject,
  ModelOption,
  ProcessedDocument,
  ProjectRunDocument,
  SkippedDocument
} from "./types";

export function needsDocumentAttention(status: string): boolean {
  return ["error", "needs_cropping", "reviewing_images", "paused", "suspended", "completed_with_errors"].includes(status);
}

export function normalizeModels(rawModels: unknown): ModelOption[] {
  if (!Array.isArray(rawModels)) {
    return [];
  }

  return rawModels
    .map((model) => {
      const item = model as Record<string, unknown>;
      return {
        id: String(item.id || item.model_id || item.name || ""),
        name: String(item.name || item.model_id || item.id || ""),
        provider: item.provider ? String(item.provider) : undefined,
        is_preset_fast: Boolean(item.is_preset_fast),
        is_preset_medium: Boolean(item.is_preset_medium),
        is_preset_powerful: Boolean(item.is_preset_powerful),
        supports_reasoning: Boolean(item.supports_reasoning),
        supports_vision: Boolean(item.supports_vision),
        supports_pdf: Boolean(item.supports_pdf),
        supported_reasoning_levels: Array.isArray(item.supported_reasoning_levels)
          ? item.supported_reasoning_levels.map(String)
          : String(item.supported_reasoning_levels || "").split(",").map((value) => value.trim()).filter(Boolean)
      };
    })
    .filter((model) => model.id && model.name);
}

export function selectDefaultModels(models: ModelOption[]): { parsingModel: string; metadataModel: string } {
  const visionModels = models.filter((model) => model.supports_vision);
  const usableModels = visionModels.length ? visionModels : models;
  const presetMedium = usableModels.find((model) => model.is_preset_medium);
  const parsing = presetMedium || usableModels.find((model) => model.id.toLowerCase().includes("pro")) || usableModels[0];
  const metadata =
    presetMedium ||
    usableModels.find((model) => model.id.toLowerCase().includes("flash")) ||
    usableModels.find((model) => model.id.toLowerCase().includes("pro")) ||
    usableModels[0];

  return {
    parsingModel: parsing?.id || "",
    metadataModel: metadata?.id || ""
  };
}

const STATUS_LABELS: Record<string, string> = {
  cancelled: "Stopped",
  completed: "Ready",
  completed_with_errors: "Ready, with errors",
  created: "Not started",
  error: "Failed",
  missing_source: "Source file missing",
  needs_cropping: "Waiting for margins",
  pausing: "Pausing",
  preparing_crop_review: "Preparing pages",
  queued: "Waiting its turn",
  reviewing_images: "Waiting for image review",
  scheduling: "Starting",
  suspended: "Interrupted"
};

export function formatStatusLabel(status: string | undefined | null): string {
  const raw = String(status || "unknown");
  if (STATUS_LABELS[raw]) return STATUS_LABELS[raw];
  return raw
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

/** A date that reads the same everywhere: 03/04 is March in one country and April in the next. */
export function formatDate(value: string | undefined | null): string {
  if (!value) {
    return "Unknown";
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unknown" : parsed.toLocaleDateString([], { dateStyle: "medium" });
}

/** What a reader calls the document. */
export function documentTitle(document: ProcessedDocument): string {
  return document.metadata?.title?.trim() || document.filename;
}

export function languageName(code: string | undefined | null): string {
  if (!code) return "";
  try {
    return new Intl.DisplayNames([], { type: "language" }).of(code) || code;
  } catch {
    return code;
  }
}

export function isFinished(status: string | undefined | null): boolean {
  return ["completed", "completed_with_errors"].includes(String(status || ""));
}

export type LibraryOrder = "newest" | "changed" | "title";

export function sortDocuments(documents: ProcessedDocument[], order: LibraryOrder): ProcessedDocument[] {
  const time = (value: string | undefined | null) => new Date(value || 0).getTime() || 0;
  return [...documents].sort((left, right) => {
    if (order === "title") {
      return documentTitle(left).localeCompare(documentTitle(right), undefined, { numeric: true, sensitivity: "base" });
    }
    return order === "changed"
      ? time(right.updated_at || right.created_at) - time(left.updated_at || left.created_at)
      : time(right.created_at) - time(left.created_at);
  });
}

export function formatDateTime(value: string | undefined | null): string {
  if (!value) {
    return "Unknown";
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unknown" : parsed.toLocaleString();
}

export function formatDuration(seconds: unknown): string | null {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) {
    return null;
  }

  const rounded = Math.round(value);
  if (rounded < 1) {
    return "Under a second";
  }
  if (rounded < 60) {
    return `${rounded}s`;
  }

  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  const pad = (number: number) => String(number).padStart(2, "0");
  return hours > 0 ? `${pad(hours)}h ${pad(minutes)}m ${pad(secs)}s` : `${pad(minutes)}m ${pad(secs)}s`;
}

/** Agents read the pages themselves, so the chosen models were not used. */
export function readByAgent(settings: ProcessedDocument["settings"]): boolean {
  if (settings?.read_by_provider) return false;
  return Boolean(settings?.mcp_page_batch_protocol) ||
    String(settings?.parsing_model || "").startsWith("carlina.passive.");
}

/** The models that were called; a document can have chosen models and need none. */
export function formatModelsUsed(settings: ProcessedDocument["settings"]): string {
  return Array.from(new Set(Object.values(settings?.models_used || {}).flat())).join(", ");
}

export function isActiveDocumentStatus(status: string | undefined | null): boolean {
  return ["preparing_crop_review", "processing", "pausing"].includes(String(status || ""));
}

export function isActiveProjectStatus(status: string | undefined | null): boolean {
  return ["queued", "running", "pausing", "paused", "waiting_for_review", "stopping"].includes(String(status || ""));
}

function wasSkipped(runEntry: ProjectRunDocument | undefined): boolean {
  return runEntry?.status === "cancelled" && Boolean(runEntry.error_message);
}

/** Show a document as its project run sees it, or as it is if the run left it alone. */
export function documentInRun(
  document: ProcessedDocument,
  runEntry: ProjectRunDocument | undefined,
  runActive: boolean
): ProcessedDocument {
  if (document.source_available === false && !isFinished(document.status)) {
    return { ...document, status: "missing_source" };
  }
  if (!runEntry || wasSkipped(runEntry)) {
    return document;
  }
  const finished = ["completed", "completed_with_errors"].includes(document.status);
  return {
    ...document,
    status: runActive && !finished ? runEntry.status : document.status,
    error_message: runEntry.error_message || document.error_message
  };
}

/** Show the documents that a run will start by itself as waiting for their turn. */
export function documentsInRuns(documents: ProcessedDocument[], projects: DocumentProject[]): ProcessedDocument[] {
  const waiting = new Set(
    projects
      .filter((project) => isActiveProjectStatus(project.latest_run?.status))
      .flatMap((project) => project.latest_run?.documents || [])
      .filter((entry) => entry.status === "queued")
      .map((entry) => entry.document_id)
  );
  return documents.map((document) =>
    waiting.has(document.id) && !isFinished(document.status) && document.source_available !== false
      ? { ...document, status: "queued" }
      : document
  );
}

export function skippedNote(runEntry: ProjectRunDocument | undefined): string {
  return wasSkipped(runEntry) ? String(runEntry?.error_message) : "";
}

export function runStartedMessage(skipped: SkippedDocument[] | undefined): string {
  const left = (skipped || []).map(
    ({ filename, reason }) => ` ${filename} ${reason.charAt(0).toLowerCase()}${reason.slice(1)}`
  );
  return `The collection is being processed.${left.join("")}`;
}

export function projectHasCompletedDocument(project: DocumentProject | null | undefined): boolean {
  return Boolean(
    project?.documents.some((entry) =>
      ["completed", "completed_with_errors"].includes(entry.document?.status || "")
    )
  );
}

export function statusTone(status: string | undefined | null): string {
  const value = String(status || "");
  if (["completed", "completed_with_errors"].includes(value)) {
    return "success";
  }
  if (["processing", "running", "queued", "preparing_crop_review"].includes(value)) {
    return "info";
  }
  if (["needs_cropping", "reviewing_images", "waiting_for_review", "paused", "pausing", "suspended"].includes(value)) {
    return "warning";
  }
  if (["error", "missing_source", "failed"].includes(value)) {
    return "danger";
  }
  if (["cancelled", "stopping"].includes(value)) {
    return "muted";
  }
  return "neutral";
}

export function clamp(number: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, number));
}

export function debounce<T extends (...args: never[]) => void>(callback: T, delayMs: number): T & { cancel: () => void } {
  let timer: ReturnType<typeof setTimeout> | null = null;
  const debounced = ((...args: Parameters<T>) => {
    if (timer) {
      clearTimeout(timer);
    }
    timer = setTimeout(() => {
      timer = null;
      callback(...args);
    }, delayMs);
  }) as T & { cancel: () => void };

  debounced.cancel = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  };

  return debounced;
}

export function stopEvent(event: Event): void {
  event.stopPropagation();
}

/** Name a download after the book. File systems allow 255 bytes, and a long title must not cost the extension. */
export function exportFilename(title: string, extension: string): string {
  const encoder = new TextEncoder();
  let name = "";
  let bytes = 0;
  for (const character of title.replace(/\s+/g, " ").trim()) {
    bytes += encoder.encode(character).length;
    if (bytes > 180) break;
    name += character;
  }
  return `${name.trim() || "Export"}.${extension}`;
}
