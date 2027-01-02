import { render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import type {
  FrontendApiClient,
  FrontendProductIdentity,
} from "@carlina/sdk";

import Header from "../../src/components/Header.svelte";
import MobileNavigation from "../../src/components/MobileNavigation.svelte";
import Sidebar from "../../src/components/Sidebar.svelte";
import SettingsNav from "../../src/routes/settings/SettingsNav.svelte";
import DocumentsHomePage from "../../src/routes/DocumentsHomePage.svelte";

const product = { name: "Carlina", short_name: "Carlina", mark: "C" } as FrontendProductIdentity;
const user = { id: "1", display_name: "Reader", is_admin: true };

afterEach(() => vi.unstubAllGlobals());

describe("Documents shell", () => {
  it("names its application and avoids requesting the absent chat directory", () => {
    const request = vi.fn();
    render(Sidebar, { props: {
      navigation: [], product, user,
      api: { request } as unknown as FrontendApiClient,
      chatEnabled: false,
      currentPath: "/addons/doc_processor/",
      collapsed: false, buildId: "synthetic",
      applicationLabel: "Documents", homeHref: "/addons/doc_processor/",
      onnavigate: vi.fn(), onnavigatehref: vi.fn(), ontoggle: vi.fn(),
    } });
    expect(screen.getByRole("link", { name: "Carlina Documents home" }).getAttribute("href"))
      .toBe("/addons/doc_processor/");
    expect(screen.queryByText("Recent")).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it("does not offer unavailable restart or placeholder notification actions", () => {
    render(Header, { props: {
      product, user, pickers: [], restartEnabled: false, notificationsEnabled: false,
      onpicker: vi.fn(), oncommand: vi.fn(), onnotifications: vi.fn(), onrestart: vi.fn(),
    } });
    expect(screen.queryByRole("button", { name: "Restart server" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Open notifications" })).toBeNull();
    expect(screen.getByRole("button", { name: /^Find anything/ })).toBeTruthy();
  });

  it("offers the menu and the settings on a small screen", async () => {
    const onmenu = vi.fn();
    render(Header, { props: {
      product, user, pickers: [], onmenu,
      onpicker: vi.fn(), oncommand: vi.fn(), onnotifications: vi.fn(), onrestart: vi.fn(),
    } });
    const trigger = screen.getByRole("button", { name: "Open menu" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    trigger.click();
    expect(onmenu).toHaveBeenCalledOnce();

    const destination = (id: string, section: string) => ({ id, label: id, href: `/${id}`, icon: "book", section, client_route: true });
    render(MobileNavigation, { props: {
      navigation: [destination("settings", "utility"), destination("library", "primary"), destination("translations", "primary")],
      currentPath: "/library", onnavigate: vi.fn(),
    } });
    expect(screen.getAllByRole("link").slice(-3).map((link) => link.textContent?.trim()))
      .toEqual(["library", "translations", "settings"]);
  });

  it("keeps supported model and tool settings accessible to an administrator", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    render(SettingsNav, { props: {
      active: "models", isAdmin: true, documents: true, navigate: vi.fn(),
    } });
    expect(screen.getAllByRole("link").map((link) => link.getAttribute("href")))
      .toEqual(["/settings/agents", "/settings/models", "/settings/routing", "/settings/sharing", "/settings/addons", "/settings/profile"]);
    expect(screen.getByRole("link", { name: "Models" }).getAttribute("aria-current"))
      .toBe("page");
    expect(screen.queryByText("Policy")).toBeNull();
  });

  it("offers setup instead of dead product links on a fresh installation", () => {
    render(DocumentsHomePage, { props: {
      bootstrap: { addons: [], feature_flags: {} },
      navigate: vi.fn(),
    } });
    expect(screen.getByRole("link", { name: "Set up tools" }).getAttribute("href"))
      .toBe("/settings/addons");
    expect(screen.getByRole("link", { name: "Open model settings" }).getAttribute("href"))
      .toBe("/settings/models");
    expect(screen.getByRole("link", { name: "Connect an AI agent" }).getAttribute("href"))
      .toBe("/settings/agents");
  });

  it("leads to the library when there is one", () => {
    const navigate = vi.fn();
    render(DocumentsHomePage, { props: {
      bootstrap: {
        addons: [{
          id: "doc_processor", name: "Document Processor", version: "1", tier: "compiled_workspace", active: true, compatible: true,
          module_url: "/workspace.js", frontend_api_range: "^1.0", legacy_routes: ["/addons/doc_processor/"], css_urls: [],
          build: { status: "built", rebuild_needed: false, log_source_id: null },
        }],
        feature_flags: { "frontend.addon.doc_processor": true },
      },
      navigate,
    } });
    expect(navigate).toHaveBeenCalledWith("/addons/doc_processor/", true, { replace: true });
    expect(screen.queryByRole("heading")).toBeNull();
  });
});
