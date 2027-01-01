import { afterEach, expect, it, vi } from "vitest";
import { mount, tick, unmount } from "svelte";
import PromptStudioModal from "./PromptStudioModal.svelte";
import type { PromptEditorSection } from "../lib/types";

afterEach(() => { document.body.replaceChildren(); vi.unstubAllGlobals(); });

it("keeps a prompt when its name is clicked and shows its state", async () => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value: function () { this.open = true; } });
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
  const sections = [{
    id: "s", title: "Section", description: "",
    fields: [{ id: "custom", name: "Extraction rules", description: "What to keep.", default_text: "DEFAULT", resolved_text: "MINE", override_text: "MINE" }]
  }] as unknown as PromptEditorSection[];
  const target = document.createElement("div");
  document.body.append(target);
  const component = mount(PromptStudioModal, { target, props: { open: true, sections } as never });
  await tick();
  const label = [...target.querySelectorAll("label")].find((item) => item.textContent === "Extraction rules")!;
  const field = target.querySelector<HTMLTextAreaElement>(".dp-prompt-field textarea")!;
  const state = () => target.querySelector(".dp-prompt-field-actions em")?.textContent;
  expect(label.control).toBe(field);
  label.click();
  await tick();
  expect(field.value).toBe("MINE");
  expect(state()).toBe("Saved Override");
  field.value = "CHANGED";
  field.dispatchEvent(new Event("input", { bubbles: true }));
  await tick();
  expect(state()).toBe("Modified");
  [...target.querySelectorAll<HTMLButtonElement>(".dp-prompt-field button")].find((item) => item.textContent === "Reset")!.click();
  await tick();
  expect(field.value).toBe("DEFAULT");
  expect(state()).toBe("Default");
  await unmount(component);
});
