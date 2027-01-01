import { cleanup, fireEvent, render, waitFor } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import ProjectsApp from "./ProjectsApp.svelte";

const project = (id, name, status) => ({ id, name, status, source_lang: "en", target_lang: "pl", settings: {} });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ProjectsApp", () => {
  it("counts the translations by status and shows only the chosen ones", async () => {
    const projects = [project("1", "River", "ready"), project("2", "Coast", "partial"), project("3", "Field", "completed")];
    vi.stubGlobal("fetch", vi.fn((url) => Promise.resolve(
      new Response(JSON.stringify(String(url).endsWith("/projects") ? projects : []), {
        headers: { "Content-Type": "application/json" }
      })
    )));
    const view = render(ProjectsApp);
    await waitFor(() => expect(view.getByRole("heading", { name: "River" })).toBeTruthy());
    const names = () => view.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(view.getByRole("button", { name: "All 3" }).getAttribute("aria-pressed")).toBe("true");

    await fireEvent.click(view.getByRole("button", { name: "Needs attention 1" }));
    expect(names()).toEqual(["Coast"]);
    await fireEvent.click(view.getByRole("button", { name: "Ready 2" }));
    expect(names()).toEqual(["River", "Field"]);
    await fireEvent.click(view.getByRole("button", { name: "Translating 0" }));
    expect(view.getByText("No translation has this status.")).toBeTruthy();
  });
});
