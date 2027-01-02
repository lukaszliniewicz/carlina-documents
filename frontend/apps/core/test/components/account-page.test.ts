import { render, screen } from "@testing-library/svelte";
import { expect, it, vi } from "vitest";

import ProfilePage from "../../src/routes/ProfilePage.svelte";
import { settingsSections } from "../../src/lib/settings-sections.ts";

const profile = {
  email: "reader@example.test", is_admin: true, preferences: "", style_reference: "",
  security: { persistent: true, envelope_version: 2, key_backend: "file", active_key_id: "k1", automation_ready: true, note: "" },
};

function open(application: { profile: string; home_url: string; label: string }) {
  render(ProfilePage, { props: {
    api: { request: vi.fn(async () => profile) },
    bootstrap: { application, build: { core: { id: "0123456789abcdef" } } },
    route: "/settings/profile", navigate: vi.fn(),
  } } as never);
}

it("shows who is signed in to Documents and offers to sign out", async () => {
  document.head.innerHTML = '<meta name="csrf-token" content="synthetic-token">';
  open({ profile: "documents", home_url: "/", label: "Documents" });
  await screen.findByRole("heading", { name: "reader@example.test" });
  expect(screen.getByRole("heading", { name: "Account" })).toBeTruthy();
  expect(screen.getByText("Interface version 0123456")).toBeTruthy();
  expect(screen.queryByText("Writing style")).toBeNull();

  const form = screen.getByRole("button", { name: "Sign out" }).closest("form") as HTMLFormElement;
  expect([form.getAttribute("action"), form.method]).toEqual(["/logout", "post"]);
  expect(new FormData(form).get("csrf_token")).toBe("synthetic-token");
});

it("keeps the notes for the assistant in the Workbench", async () => {
  open({ profile: "workbench", home_url: "/", label: "Workbench" });
  expect(await screen.findByText("Writing style")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Profile" })).toBeTruthy();
});

it("lists only the settings that Documents has a use for", () => {
  const labels = (documents: boolean) => settingsSections(true, documents).map((item) => item.label);
  expect(labels(true)).toContain("Account");
  expect(labels(true)).not.toContain("Sharing");
  expect(labels(false)).toEqual(expect.arrayContaining(["Profile", "Sharing"]));
});
