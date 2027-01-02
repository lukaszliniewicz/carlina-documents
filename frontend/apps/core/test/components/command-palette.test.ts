import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { FrontendBootstrap } from "@carlina/sdk";

import CommandPalette from "../../src/components/CommandPalette.svelte";

const addon = (id: string) => ({
  id, name: id, version: "1", tier: "compiled_workspace", active: true, compatible: true,
  module_url: "/workspace.js", frontend_api_range: "^1.0", legacy_routes: [`/addons/${id}/`], css_urls: [],
  build: { status: "built", rebuild_needed: false, log_source_id: null },
});

const bootstrap = {
  application: { profile: "documents", label: "Documents", home_url: "/addons/doc_processor/" },
  user: { id: "1", display_name: "Reader", is_admin: true },
  addons: [addon("doc_processor"), addon("translator")],
  feature_flags: { "frontend.addon.doc_processor": true, "frontend.addon.translator": true },
  ui_contributions: [{
    id: "workspace", addon_id: "doc_processor", kind: "workspace", title: "Document Processor", description: "",
    routes: ["/addons/doc_processor/"], entrypoint_kinds: [], component_id: null, section: "Workspaces", icon: "", status: "active",
  }],
  ui_components: [],
} as unknown as FrontendBootstrap;

const navigation = [
  { id: "addon:doc_processor", label: "Library", href: "/addons/doc_processor/", icon: "book", section: "primary", client_route: true },
  { id: "settings", label: "Settings", href: "/settings", icon: "settings", section: "utility", client_route: true },
];

const lists: Record<string, unknown> = {
  "/addons/doc_processor/api/documents": [
    { id: "a b", filename: "scan-0041.pdf", metadata: { title: "The River Archive" } },
    { id: "c", filename: "Coast.pdf", metadata: null },
  ],
  "/addons/translator/api/projects": [
    { id: "t", name: "Archive \u017beglugi", target_language: "pl" },
  ],
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: URL) => {
    const list = lists[new URL(url).pathname];
    return list
      ? new Response(JSON.stringify(list), { headers: { "Content-Type": "application/json" } })
      : new Response("{}", { status: 500 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function open() {
  const props = { open: true, bootstrap, navigation, onclose: vi.fn(), onopencomponent: vi.fn(), onselect: vi.fn() };
  render(CommandPalette, { props });
  return { ...props, field: screen.getByRole("combobox") };
}

const names = () => screen.queryAllByRole("option").map((option) => option.textContent?.replace(/\s+/g, " ").trim());

it("finds documents and translations by their names, then the pages", async () => {
  const { field, onselect, onclose } = open();
  expect(names()).toEqual([
    "Library", "Settings", "AI agents Settings", "Models Settings", "Default models Settings",
    "Sharing Settings", "Addons Settings", "Profile Settings",
  ]);
  await fireEvent.input(field, { target: { value: "archive" } });
  await waitFor(() => expect(names()).toEqual([
    "Archive \u017beglugi Translation into pl", "The River Archive Document, scan-0041.pdf",
  ]));
  // Capitals and accents do not matter, and a file is also found by its own name.
  await fireEvent.input(field, { target: { value: "zeglugi ARCH" } });
  expect(names()).toHaveLength(1);
  await fireEvent.input(field, { target: { value: "0041" } });
  await fireEvent.keyDown(field, { key: "Enter" });
  expect(onselect).toHaveBeenCalledWith("/addons/doc_processor/documents/a%20b", true);
  expect(onclose).toHaveBeenCalledOnce();
});

it("marks the chosen entry for a screen reader and closes with the first Escape", async () => {
  const { field, onclose } = open();
  await fireEvent.keyDown(field, { key: "ArrowDown" });
  const chosen = screen.getByRole("option", { selected: true });
  expect(chosen.textContent).toContain("Settings");
  expect(field.getAttribute("aria-activedescendant")).toBe(chosen.id);
  await fireEvent.input(field, { target: { value: "nothing like it" } });
  expect(await screen.findByText("Nothing matches \u201cnothing like it\u201d.")).toBeTruthy();
  await fireEvent.keyDown(field, { key: "Escape" });
  expect(onclose).toHaveBeenCalledOnce();
});

it("says so when a list did not answer", async () => {
  const projects = lists["/addons/translator/api/projects"];
  delete lists["/addons/translator/api/projects"];
  const { field } = open();
  await fireEvent.input(field, { target: { value: "archive" } });
  expect(await screen.findByText("Not all documents and translations could be searched.")).toBeTruthy();
  expect(names()).toEqual(["The River Archive Document, scan-0041.pdf"]);
  lists["/addons/translator/api/projects"] = projects;
});
