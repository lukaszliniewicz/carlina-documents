import { describe, expect, it } from "vitest";
import type { ModelOption, ProcessedDocument, ProjectRunDocument } from "./types";
import { documentInRun, exportFilename, formatModelsUsed, readByAgent, runStartedMessage, selectDefaultModels, skippedNote } from "./utils";

const model = (id: string, overrides: Partial<ModelOption> = {}): ModelOption => ({ id, name: id, ...overrides });

describe("exportFilename", () => {
  it.each([
    ["A  book\n title ", "A book title.pdf"],
    ["", "Export.pdf"],
    ["a".repeat(300), `${"a".repeat(180)}.pdf`],
    ["本".repeat(300), `${"本".repeat(60)}.pdf`],
    ["\u{20000}".repeat(100), `${"\u{20000}".repeat(45)}.pdf`]
  ])("keeps the extension of %j", (title, expected) => {
    expect(exportFilename(title, "pdf")).toBe(expected);
  });
});

describe("selectDefaultModels", () => {
  it("prefers a vision-capable preset over a text-only preset for PDF Book Quality", () => {
    const defaults = selectDefaultModels([
      model("text-medium", { is_preset_medium: true }),
      model("vision-pro", { supports_vision: true }),
      model("vision-flash", { supports_vision: true }),
      model("vision-medium", { supports_vision: true, is_preset_medium: true })
    ]);

    expect(defaults).toEqual({ parsingModel: "vision-medium", metadataModel: "vision-medium" });
  });

  it("uses a vision Pro for extraction and a vision Flash for metadata without a vision preset", () => {
    const defaults = selectDefaultModels([
      model("text-flash"),
      model("vision-pro", { supports_vision: true }),
      model("vision-flash", { supports_vision: true })
    ]);

    expect(defaults).toEqual({ parsingModel: "vision-pro", metadataModel: "vision-flash" });
  });

  it("falls back safely when no vision-capable model is available", () => {
    expect(selectDefaultModels([model("text-pro"), model("text-flash")])).toEqual({
      parsingModel: "text-pro",
      metadataModel: "text-flash"
    });
    expect(selectDefaultModels([])).toEqual({ parsingModel: "", metadataModel: "" });
  });
});

describe("documents in a project run", () => {
  const document = (status: string) =>
    ({ id: "book", filename: "book.pdf", status, error_message: null }) as ProcessedDocument;
  const entry = (status: string, error_message: string | null = null) =>
    ({ id: "entry", document_id: "book", position: 0, status, error_message }) as ProjectRunDocument;
  const reason = "Skipped: an agent is working on this document.";

  it("shows a skipped document as it is, with the reason", () => {
    const skipped = entry("cancelled", reason);

    expect(documentInRun(document("processing"), skipped, true).status).toBe("processing");
    expect(skippedNote(skipped)).toBe(reason);
  });

  it("shows the progress of the run for its own documents", () => {
    expect(documentInRun(document("created"), entry("queued"), true).status).toBe("queued");
    expect(documentInRun(document("created"), entry("queued"), false).status).toBe("created");
    expect(documentInRun(document("completed"), entry("queued"), true).status).toBe("completed");
    expect(documentInRun(document("error"), entry("error", "Broken."), true).error_message).toBe("Broken.");
    expect(skippedNote(entry("cancelled"))).toBe("");
  });

  it("names the documents that a new run leaves out", () => {
    expect(runStartedMessage([])).toBe("The collection is being processed.");
    expect(runStartedMessage([{ id: "book", filename: "book.pdf", reason }])).toBe(
      "The collection is being processed. book.pdf skipped: an agent is working on this document."
    );
  });
});

describe("formatModelsUsed", () => {
  it("names the models that were called, not the chosen ones", () => {
    const chosen = { parsing_model: "chosen-model", metadata_model: "chosen-model" };
    expect(formatModelsUsed(chosen)).toBe("");
    expect(formatModelsUsed({ ...chosen, models_used: { extraction: ["a", "b"], metadata: ["a"] } })).toBe("a, b");
  });
});

describe("readByAgent", () => {
  it("recognises agent runs from before and after the placeholder models", () => {
    expect(readByAgent({ parsing_model: "carlina.passive.document" })).toBe(true);
    expect(readByAgent({ parsing_model: "my-model", mcp_page_batch_protocol: "carlina.pdf-page-batch.v1" })).toBe(true);
    expect(readByAgent({ parsing_model: "my-model" })).toBe(false);
  });

  it("names the model again when a provider read the book after a failed agent run", () => {
    const settings = { parsing_model: "my-model", mcp_page_batch_protocol: "carlina.pdf-page-batch.v1" };
    expect(readByAgent({ ...settings, read_by_provider: true })).toBe(false);
  });
});
