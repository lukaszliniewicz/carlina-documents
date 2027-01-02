import { mount, tick, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App.svelte";
import { documentAddress, libraryAddress, readAddress } from "./lib/address";
import { createProject, getDocument, loadDocuments, loadEngines, loadModels, loadProjects, uploadDocument, uploadProjectDocuments } from "./lib/api";
import type { DocumentProject, ProcessedDocument } from "./lib/types";

vi.mock("./lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./lib/api")>()),
  loadReasoningSettings: vi.fn().mockResolvedValue({}),
  loadModels: vi.fn().mockResolvedValue([]),
  loadEngines: vi.fn().mockResolvedValue([]),
  loadPromptEditor: vi.fn().mockResolvedValue({ sections: [] }),
  loadProjects: vi.fn().mockResolvedValue([]),
  loadDocuments: vi.fn(),
  getDocument: vi.fn(),
  uploadDocument: vi.fn(),
  uploadProjectDocuments: vi.fn(),
  createProject: vi.fn()
}));

const river: ProcessedDocument = {
  id: "river",
  filename: "scan-0041.pdf",
  status: "completed",
  created_at: "2026-12-30T10:00:00Z",
  source_available: true,
  open_issues: 2,
  metadata: { title: "The River Archive", author: "A. Writer", language: "de" }
};
const coast: ProcessedDocument = {
  id: "coast",
  filename: "Coast.pdf",
  status: "created",
  created_at: "2026-12-31T10:00:00Z",
  source_available: true
};
const letters: DocumentProject = {
  id: "letters",
  name: "Letters",
  settings: {},
  document_count: 1,
  created_at: "2026-12-01",
  updated_at: "2026-12-01",
  documents: [{ id: "entry", document_id: "coast", position: 0, document: coast }]
};

let component: ReturnType<typeof mount> | undefined;
let target: HTMLElement;
const navigate = vi.fn((href: string) => {
  void (component as unknown as { showPath(path: string): Promise<void> }).showPath(href);
});

async function open(currentPath = "/addons/doc_processor/"): Promise<void> {
  target = document.createElement("div");
  document.body.append(target);
  component = mount(App, { target, props: { currentPath, navigate } });
  await vi.waitFor(() => expect(target.textContent).not.toContain("Loading your documents"));
  await tick();
}

function button(name: string, within: ParentNode = target): HTMLButtonElement {
  return [...within.querySelectorAll("button")].find((item) => item.textContent?.trim().startsWith(name))!;
}

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.mocked(loadDocuments).mockReset().mockResolvedValue([river, coast]);
  vi.mocked(loadProjects).mockReset().mockResolvedValue([]);
  vi.mocked(getDocument).mockReset().mockResolvedValue({
    ...river,
    output_html: '<p>Text<a href="#n1">1</a></p><p id="n1">A note</p><p id="100%"><a href="#100%">2</a></p>',
    preview_html: '<p>Text<a href="#n1">1</a></p><p id="n1">A note</p><p id="100%"><a href="#100%">2</a></p>'
  });
  vi.mocked(uploadDocument).mockReset().mockResolvedValue(river);
  vi.mocked(uploadProjectDocuments).mockReset().mockResolvedValue(letters);
  vi.mocked(createProject).mockReset().mockResolvedValue(letters);
  navigate.mockClear();
});

afterEach(async () => {
  if (component) await unmount(component);
  component = undefined;
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("addresses", () => {
  it.each([
    [documentAddress("a b", { view: "issues", collection: "c" }), { document: "a b", view: "issues", collection: "c" }],
    [documentAddress("river"), { document: "river", view: "text", collection: null }],
    [libraryAddress("letters"), { document: null, collection: "letters" }],
    ["/addons/doc_processor/?document_id=river", { document: "river", review: null }],
    ["/addons/doc_processor/documents/100%", { document: null, collection: null }],
    ["/addons/doc_processor/?document_id=river&review=images", { document: null, review: "images", reviewed: "river" }]
  ])("reads %s", (path, expected) => {
    expect(readAddress(path)).toMatchObject(expected);
  });
});

describe("the library", () => {
  it("names a document by its title and says what is open about it", async () => {
    await open();
    const row = target.querySelector("article:nth-of-type(2)")!;
    expect(row.querySelector("strong")?.textContent).toBe("The River Archive");
    expect(row.textContent).toContain("A. Writer");
    expect(row.textContent).toContain("scan-0041.pdf");
    expect(row.textContent).toContain("German");

    button("2 open issues", row).click();
    expect(navigate).toHaveBeenCalledWith("/addons/doc_processor/documents/river?view=issues");
  });

  it("sorts by title", async () => {
    await open();
    const order = target.querySelector<HTMLSelectElement>('[aria-label="Order"]')!;
    order.value = "title";
    order.dispatchEvent(new Event("change", { bubbles: true }));
    await tick();
    expect([...target.querySelectorAll("article strong")].map((item) => item.textContent)).toEqual(["Coast.pdf", "The River Archive"]);
  });

  it("shows the documents although nothing can be imported at the moment", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.mocked(loadEngines).mockRejectedValueOnce(new Error("not active"));
    await open();
    expect(target.textContent).toContain("The River Archive");
  });

  it("does not call a library empty that it could not read", async () => {
    vi.mocked(loadDocuments).mockRejectedValueOnce(new Error("offline"));
    await open();
    expect(target.textContent).toContain("Your library could not be loaded");
    expect(target.textContent).not.toContain("No documents yet");
    button("Try again").click();
    await vi.waitFor(() => expect(target.textContent).toContain("The River Archive"));
  });

  it("leaves a document alone that the run of a collection will start", async () => {
    vi.mocked(loadProjects).mockResolvedValue([{
      ...letters,
      latest_run: {
        id: "run", project_id: "letters", status: "running", concurrency_limit: 1, pause_requested: false, stop_requested: false,
        created_at: "2026-12-31", documents: [{ id: "entry", document_id: "coast", position: 0, status: "queued" }]
      }
    }]);
    await open();
    const row = target.querySelector("article")!;
    expect(row.textContent).toContain("Waiting its turn");
    expect(button("Start", row)).toBeUndefined();
  });
});

describe("an address", () => {
  it("opens a document in a view, follows its links inside, and leads back", async () => {
    await open("/addons/doc_processor/documents/river?view=issues");
    await vi.waitFor(() => expect(target.querySelector("dialog[open] h2")?.textContent).toBe("The River Archive"));
    button("Review issues").click();
    await vi.waitFor(() => expect(navigate).toHaveBeenLastCalledWith("/addons/doc_processor/documents/river", { replace: true }));

    const link = await vi.waitFor(() => target.querySelector<HTMLAnchorElement>('.dp-preview-pane a[href="#n1"]')!);
    const click = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.dispatchEvent(click);
    expect(click.defaultPrevented).toBe(true);
    expect(document.activeElement?.id).toBe("n1");
    const odd = target.querySelector<HTMLAnchorElement>('.dp-preview-pane a[href="#100%"]')!;
    odd.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(document.activeElement?.id).toBe("100%");

    target.querySelector<HTMLButtonElement>('dialog[open] [aria-label="Close"]')!.click();
    await vi.waitFor(() => expect(navigate).toHaveBeenLastCalledWith("/addons/doc_processor/"));
    expect(target.querySelector("dialog[open]")).toBeNull();
  });

  it("looks for its document again once the library can be read", async () => {
    await open();
    vi.mocked(loadDocuments).mockRejectedValueOnce(new Error("offline"));
    navigate("/addons/doc_processor/documents/later");
    await vi.waitFor(() => expect(target.textContent).toContain("Connection interrupted"));
    expect(target.textContent).not.toContain("not in your library");

    vi.mocked(loadDocuments).mockResolvedValue([river, { ...river, id: "later" }]);
    button("Retry now").click();
    await vi.waitFor(() => expect(target.querySelector("dialog[open] h2")).toBeTruthy());
    expect(getDocument).toHaveBeenLastCalledWith("later", expect.anything());
  });

  it("changes the view of the document that is open, and closes the dialogs of another", async () => {
    vi.mocked(loadDocuments).mockResolvedValue([river, { ...coast, status: "needs_cropping" }]);
    await open("/addons/doc_processor/documents/river");
    await vi.waitFor(() => expect(target.querySelector(".dp-preview-pane p")).toBeTruthy());
    navigate("/addons/doc_processor/documents/river?view=markdown");
    await vi.waitFor(() => expect(target.querySelector("dialog[open]")?.textContent).toContain("No Markdown output available."));
    expect(getDocument).toHaveBeenCalledOnce();

    navigate("/addons/doc_processor/?document_id=coast&review=crop");
    await vi.waitFor(() => expect(target.querySelector("dialog[open]")?.textContent).toContain("Crop and start"));
    navigate("/addons/doc_processor/");
    await vi.waitFor(() => expect(target.querySelector("dialog[open]")).toBeNull());
  });

  it("says why a document cannot be opened", async () => {
    await open("/addons/doc_processor/documents/coast");
    await vi.waitFor(() => expect(target.textContent).toContain("“Coast.pdf” cannot be opened yet: not started."));
    expect(navigate).toHaveBeenCalledWith("/addons/doc_processor/", { replace: true });
  });

  it("opens a collection", async () => {
    vi.mocked(loadProjects).mockResolvedValue([letters]);
    await open("/addons/doc_processor/collections/letters");
    expect(target.querySelector("h1")?.textContent).toBe("Letters");
    expect(target.textContent).toContain("1. Coast.pdf");
    button("Library").click();
    await vi.waitFor(() => expect(target.querySelector("h1")?.textContent).toBe("Library"));
  });
});

describe("an import", () => {
  async function choose(...files: File[]) {
    button("Import").click();
    await tick();
    const input = target.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { configurable: true, value: files });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await tick();
    target.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
  }

  it("keeps the files that were refused, and only those", async () => {
    vi.mocked(uploadDocument).mockRejectedValueOnce(new Error("The file is empty."));
    await open();
    await choose(new File([""], "empty.txt"), new File(["text"], "full.txt"));
    await vi.waitFor(() => expect(target.querySelector('dialog [role="alert"]')?.textContent).toContain("empty.txt: The file is empty."));
    expect(uploadDocument).toHaveBeenCalledTimes(2);
    expect([...target.querySelectorAll(".dp-selected-files span")].map((item) => item.textContent)).toEqual(["empty.txt"]);

    target.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() => expect(target.textContent).toContain("Imported empty.txt."));
    expect(target.querySelector("dialog[open]")).toBeNull();
  });

  it("uses for every file the settings that it was started with", async () => {
    const sent: unknown[] = [];
    let finish = () => {};
    vi.mocked(uploadDocument).mockImplementation((_file, settings) => {
      sent.push(settings);
      return new Promise((resolve) => { finish = () => resolve(river); });
    });
    await open();
    await choose(new File(["a"], "a.txt"), new File(["b"], "b.txt"));
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    const before = structuredClone(sent[0]);
    finish();
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toBe(sent[0]);
    expect(sent[1]).toEqual(before);
    finish();
    await vi.waitFor(() => expect(target.textContent).toContain("Imported 2 documents."));
  });

  it("goes into the collection that is open", async () => {
    vi.mocked(loadProjects).mockResolvedValue([letters]);
    vi.mocked(loadModels).mockResolvedValue([]);
    await open("/addons/doc_processor/collections/letters");
    await choose(new File(["text"], "second.txt"));
    await vi.waitFor(() => expect(uploadProjectDocuments).toHaveBeenCalledOnce());
    expect(vi.mocked(uploadProjectDocuments).mock.calls[0][0]).toBe("letters");
    await vi.waitFor(() => expect(target.textContent).toContain("Added second.txt to “Letters”."));
  });
});

describe("a new collection", () => {
  it("keeps the name and says in the dialog why it was refused", async () => {
    vi.mocked(createProject).mockRejectedValueOnce(new Error("There is a collection of that name."));
    await open();
    button("New collection").click();
    await tick();
    const name = target.querySelector<HTMLInputElement>("#dp-collection-name")!;
    name.value = "Letters";
    name.dispatchEvent(new Event("input", { bubbles: true }));
    await tick();
    button("Create collection").click();
    await vi.waitFor(() => expect(target.querySelector('dialog [role="alert"]')?.textContent).toBe("There is a collection of that name."));
    expect(target.querySelector<HTMLInputElement>("#dp-collection-name")!.value).toBe("Letters");

    button("Create collection").click();
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith("/addons/doc_processor/collections/letters"));
    expect(target.querySelector("#dp-collection-name")).toBeNull();
  });
});
