import { mount, tick, unmount } from "svelte";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import App from "./App.svelte";
import { loadDocuments, loadModels, uploadDocument } from "./lib/api";

vi.mock("./lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./lib/api")>()),
  loadReasoningSettings: vi.fn().mockResolvedValue({}),
  loadModels: vi.fn().mockResolvedValue([]),
  loadEngines: vi.fn().mockResolvedValue([]),
  loadPromptEditor: vi.fn().mockResolvedValue({ sections: [] }),
  loadProjects: vi.fn().mockResolvedValue([]),
  loadDocuments: vi.fn(),
  uploadDocument: vi.fn().mockResolvedValue({})
}));

const book = {
  id: "doc-1",
  filename: "River.pdf",
  status: "processing",
  created_at: "2026-12-31",
  source_available: true,
  agent: { state: "waiting" as const, last_activity_at: null }
};

let component: Record<string, unknown> | undefined;

function open(props = {}): HTMLElement {
  const target = document.createElement("div");
  document.body.append(target);
  component = mount(App, { target, props });
  return target;
}

function button(target: ParentNode, name: string): HTMLButtonElement {
  return [...target.querySelectorAll("button")].find((item) => item.textContent?.includes(name))!;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(async () => {
  if (component) await unmount(component);
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("says that a document waits for an agent and offers the message for it", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  vi.mocked(loadDocuments).mockResolvedValue([book]);
  const target = open();

  await vi.waitFor(() => expect(target.textContent).toContain("Waiting for an AI agent"));
  expect(target.textContent).toContain("No agent has taken it yet");
  expect(button(target, "Waiting for an agent").querySelector("span")?.textContent).toBe("1");
  expect(button(target, "Processing").querySelector("span")?.textContent).toBe("0");
  button(target, "Copy message for your agent").click();
  await vi.waitFor(() => expect(writeText).toHaveBeenCalledOnce());
  expect(writeText.mock.calls[0][0]).toContain("document_id doc-1");
});

it("notices what an agent does while the library is open", async () => {
  vi.mocked(loadDocuments).mockReset().mockResolvedValueOnce([]).mockResolvedValue([book]);
  const target = open();
  await vi.waitFor(() => expect(loadDocuments).toHaveBeenCalledOnce());
  await vi.advanceTimersByTimeAsync(20000);
  await tick();
  expect(target.textContent).toContain("River.pdf");
});

it("imports a PDF for an agent without any model", async () => {
  vi.mocked(loadDocuments).mockResolvedValue([]);
  vi.mocked(loadModels).mockResolvedValue([]);
  const target = open();
  await vi.waitFor(() => expect(target.textContent).toContain("No documents yet"));
  button(target, "Import").click();
  await tick();
  const input = target.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { value: [new File(["%PDF"], "River.pdf")] });
  input.dispatchEvent(new Event("change", { bubbles: true }));
  await tick();

  expect(target.textContent).toContain("Who reads the pages?");
  expect(target.textContent).not.toContain("Extraction model");
  button(target, "Import for my agent").click();
  await vi.waitFor(() => expect(uploadDocument).toHaveBeenCalledOnce());
  expect(vi.mocked(uploadDocument).mock.calls[0][1].reader).toBe("agent");
});

it("opens the review that an agent gave a link to", async () => {
  vi.mocked(loadDocuments).mockResolvedValue([{ ...book, agent: null, status: "needs_cropping" }]);
  const target = open({ currentPath: "/addons/doc_processor/?document_id=doc-1&review=crop" });
  await vi.waitFor(() => expect(target.querySelector("dialog[open]")).toBeTruthy());
});

it("keeps the page that was asked for while the library was loading", async () => {
  const [first, second] = ["doc-1", "doc-2"].map((id) => ({ ...book, id, title: id, agent: null, status: "needs_cropping" }));
  let arrive: (documents: unknown) => void = () => {};
  vi.mocked(loadDocuments).mockReset()
    .mockImplementationOnce(() => new Promise((resolve) => { arrive = resolve as typeof arrive; }))
    .mockResolvedValue([first, second] as never);
  const target = open({ currentPath: "/addons/doc_processor/?document_id=doc-1&review=crop" });
  await vi.waitFor(() => expect(loadDocuments).toHaveBeenCalledOnce());
  const shown = (component as { showPath(path: string): Promise<void> }).showPath("/addons/doc_processor/");
  arrive([first, second]);
  await shown;
  await vi.advanceTimersByTimeAsync(1000);
  await tick();
  expect(target.querySelector("dialog[open]")).toBeNull();
});

it("follows such a link also when the next look at the library overtakes it", async () => {
  const waiting = { ...book, agent: null, status: "needs_cropping" };
  vi.mocked(loadDocuments).mockReset()
    .mockResolvedValueOnce([])
    .mockImplementationOnce((signal) => new Promise((_resolve, reject) => {
      signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    }))
    .mockResolvedValue([waiting]);
  const target = open();
  await vi.waitFor(() => expect(loadDocuments).toHaveBeenCalledOnce());
  await vi.advanceTimersByTimeAsync(1000);

  const shown = (component as { showPath(path: string): Promise<void> })
    .showPath("/addons/doc_processor/?document_id=doc-1&review=crop");
  await vi.advanceTimersByTimeAsync(20000);
  await shown;
  await tick();
  expect(target.querySelector("dialog[open]")).toBeTruthy();
});
