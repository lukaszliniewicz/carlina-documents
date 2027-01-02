import { afterEach, describe, expect, it, vi } from "vitest";
import { mount, tick, unmount } from "svelte";
import UploadPanel from "./UploadPanel.svelte";
import { defaultProcessingSettings } from "../lib/options";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("UploadPanel PDF options", () => {
  it("mounts PDF controls immediately and removes them when the file is cleared", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(
          new Response(JSON.stringify({ slots: {} }), {
            status: 200,
            headers: { "Content-Type": "application/json" }
          })
        )
      )
    );

    const target = document.createElement("div");
    document.body.append(target);
    const component = mount(UploadPanel, {
      target,
      props: {
        settings: defaultProcessingSettings(),
        engines: [
          { id: "auto", name: "Auto" },
          { id: "llm_vision", name: "LLM Vision" }
        ],
        models: [
          {
            id: "model-1",
            name: "Vision model",
            provider: "Test provider",
            supports_vision: true,
            supports_reasoning: true,
            supported_reasoning_levels: []
          }
        ]
      }
    });

    try {
      await tick();
      expect(target.textContent).not.toContain("PDF Cleanup");
      expect(target.textContent).not.toContain("Models");

      const fileInput = target.querySelector('input[type="file"]');
      expect(fileInput).toBeInstanceOf(HTMLInputElement);
      Object.defineProperty(fileInput, "files", {
        configurable: true,
        value: [new File(["%PDF"], "sample.PDF", { type: "application/pdf" })]
      });
      fileInput?.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();

      expect(target.textContent).toContain("Models");
      expect(target.textContent).toContain("PDF Cleanup");
      expect(target.textContent).toContain("Metadata");
      expect(target.textContent).toContain("keeps footnotes");
      expect(target.textContent).toContain("Images and Cropping");
      expect(target.textContent).toContain("Concurrency");
      expect(target.textContent).not.toContain("Extraction reasoning");
      expect(target.textContent).not.toContain("Metadata reasoning");
      const evaluation = Array.from(target.querySelectorAll("label")).find((label) =>
        label.textContent?.includes("Optional two-pass evaluation")
      )?.querySelector("input") as HTMLInputElement | null;
      expect(evaluation?.checked).toBe(false);

      const boundary = Array.from(target.querySelectorAll("label")).find((label) =>
        label.textContent?.includes("Optional visual boundary correction")
      )?.querySelector("input") as HTMLInputElement;
      expect(boundary.checked).toBe(false);
      boundary.checked = true;
      boundary.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();
      expect(boundary.checked).toBe(true);
      expect((target.querySelector("#docproc-processing-profile") as HTMLSelectElement).value).toBe("book_quality");
      boundary.checked = false;
      boundary.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();
      expect(boundary.checked).toBe(false);

      const clearButton = target.querySelector('button[aria-label="Leave out sample.PDF"]');
      expect(clearButton).toBeInstanceOf(HTMLButtonElement);
      clearButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await tick();

      expect(target.textContent).not.toContain("Models");
      expect(target.textContent).not.toContain("PDF Cleanup");
      expect(target.textContent).not.toContain("Metadata");
      expect(target.textContent).not.toContain("Images and Cropping");
      expect(target.textContent).not.toContain("Concurrency");
    } finally {
      unmount(component);
      target.remove();
    }
  });

  it("offers only the reasoning levels advertised by the selected model", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(
          new Response(JSON.stringify({ slots: {} }), {
            status: 200,
            headers: { "Content-Type": "application/json" }
          })
        )
      )
    );

    const target = document.createElement("div");
    document.body.append(target);
    const component = mount(UploadPanel, {
      target,
      props: {
        settings: {
          ...defaultProcessingSettings(),
          parsing_model: "model-1",
          metadata_model: "model-1"
        },
        engines: [{ id: "llm_vision", name: "LLM Vision" }],
        models: [
          {
            id: "model-1",
            name: "Vision model",
            provider: "Test provider",
            supports_vision: true,
            supports_reasoning: true,
            supported_reasoning_levels: ["off", "high"]
          }
        ]
      }
    });

    try {
      const fileInput = target.querySelector('input[type="file"]');
      Object.defineProperty(fileInput, "files", {
        configurable: true,
        value: [new File(["%PDF"], "sample.pdf", { type: "application/pdf" })]
      });
      fileInput?.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();

      for (const labelText of ["Extraction reasoning", "Metadata reasoning"]) {
        const select = Array.from(target.querySelectorAll("label")).find((label) =>
          label.textContent?.includes(labelText)
        )?.querySelector("select");
        expect(Array.from(select?.options ?? []).map((option) => option.value)).toEqual([
          "default",
          "off",
          "high"
        ]);
      }
    } finally {
      unmount(component);
      target.remove();
    }
  });
});

describe("UploadPanel files and engines", () => {
  const models = [{ id: "model-1", name: "Vision model", provider: "Test", supports_vision: true }];
  let component: Record<string, unknown> | undefined;

  function open(props = {}, events = {}): HTMLElement {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ slots: {} }), { headers: { "Content-Type": "application/json" } })));
    const target = document.createElement("div");
    document.body.append(target);
    component = mount(UploadPanel, {
      target,
      props: { settings: defaultProcessingSettings(), engines: [{ id: "marker", name: "Marker" }], models, ...props },
      events
    });
    return target;
  }

  async function choose(target: HTMLElement, ...names: string[]) {
    const input = target.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { configurable: true, value: names.map((name) => new File(["text"], name, { lastModified: 1 })) });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await tick();
  }

  afterEach(async () => {
    if (component) await unmount(component);
    component = undefined;
    document.body.replaceChildren();
  });

  it("offers the options of the engine that is chosen", async () => {
    const target = open();
    await choose(target, "scan.pdf");
    expect(target.textContent).toContain("PDF Cleanup");
    const choice = async (selector: string, value: string) => {
      const select = target.querySelector<HTMLSelectElement>(selector)!;
      select.value = value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      await tick();
    };
    await choice("#docproc-processing-profile", "custom");
    await choice("#docproc-engine-select", "marker");

    expect(target.textContent).toContain("Force OCR");
    expect(target.textContent).not.toContain("PDF Cleanup");
  });

  it("takes several files, once each, and goes on naming what it refused", async () => {
    const upload = vi.fn();
    const target = open({}, { upload });
    await choose(target, "one.epub", "two.docx", "old.doc");
    expect(target.querySelector('[role="alert"]')?.textContent).toContain("old.doc cannot be imported");
    await choose(target, "two.docx", "three.txt");
    expect([...target.querySelectorAll("li span")].map((item) => item.textContent)).toEqual(["one.epub", "two.docx", "three.txt"]);
    expect(target.querySelector('[role="alert"]')?.textContent).toContain("old.doc cannot be imported");

    target.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    expect(upload).toHaveBeenCalledOnce();
  });

  it("asks for a model that can read images, until the PDF is left out", async () => {
    const upload = vi.fn();
    const target = open({ models: [] }, { upload });
    await choose(target, "scan.pdf");
    target.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await tick();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain("No usable models");
    expect(upload).not.toHaveBeenCalled();

    target.querySelector<HTMLButtonElement>('[aria-label="Leave out scan.pdf"]')!.click();
    await tick();
    expect(target.querySelector('[role="alert"]')).toBeNull();
  });
});
