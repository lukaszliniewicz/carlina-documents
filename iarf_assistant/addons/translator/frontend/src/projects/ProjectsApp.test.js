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

  it("creates a translation for an agent when no model is set up", async () => {
    const sent = [];
    const answers = { "/projects": [], "/document_sources": [{ id: "doc-1", filename: "River.epub", status: "completed" }] };
    vi.stubGlobal("fetch", vi.fn((url, init) => {
      if (init?.method === "POST") sent.push(JSON.parse(init.body));
      const found = Object.entries(answers).find(([end]) => String(url).split("?")[0].endsWith(end));
      return Promise.resolve(new Response(JSON.stringify(found ? found[1] : []), {
        headers: { "Content-Type": "application/json" }
      }));
    }));
    const view = render(ProjectsApp);
    await fireEvent.click(await view.findByRole("button", { name: "New Project" }));

    const agent = await view.findByRole("radio", { name: /My AI agent/ });
    await waitFor(() => expect(agent.checked).toBe(true));
    expect(view.queryByLabelText(/Translator Model/)).toBeNull();
    await fireEvent.input(view.getByLabelText("Project Name"), { target: { value: "River" } });
    await fireEvent.input(view.getByLabelText("Target Language"), { target: { value: "German" } });
    const create = view.getByRole("button", { name: "Create Project" });
    await waitFor(() => expect(create.disabled).toBe(false));
    await fireEvent.submit(create.form || document.querySelector("#translator-project-create-form"));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ execution_mode: "passive", document_id: "doc-1", enable_research: false });
    expect(sent[0]).not.toHaveProperty("translator_model");
  });

  it("keeps the agent that was chosen while the models were loading", async () => {
    let showModels;
    const models = new Promise((resolve) => { showModels = resolve; });
    const json = (value) => new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal("fetch", vi.fn((url) => String(url).includes("/api/llm/models") ? models : Promise.resolve(json([]))));
    const view = render(ProjectsApp);
    await fireEvent.click(await view.findByRole("button", { name: "New Project" }));
    const agent = await view.findByRole("radio", { name: /My AI agent/ });
    expect(agent.checked).toBe(false);
    await fireEvent.click(agent);
    const source = view.getByRole("combobox", { name: /Source type/i });
    await fireEvent.change(source, { target: { value: "subtitle_studio" } });

    showModels(json([{ id: "provider/reader-pro", name: "Reader" }]));
    await vi.waitFor(() => expect(view.container.textContent).toContain("Reader"));
    await fireEvent.change(source, { target: { value: "document" } });
    await waitFor(() => expect(view.getByRole("radio", { name: /A model/ }).disabled).toBe(false));
    expect(view.getByRole("radio", { name: /My AI agent/ }).checked).toBe(true);
  });

  it("goes on looking for new translations while one is being made, and after a failure", async () => {
    vi.useFakeTimers();
    try {
      const json = (value) => new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
      let list = () => Promise.reject(new TypeError("Failed to fetch"));
      vi.stubGlobal("fetch", vi.fn((url) => {
        const path = String(url);
        if (path.endsWith("/status")) return Promise.resolve(json({ project_id: "1", status: "translating", latest_operation: null }));
        return path.endsWith("/projects") ? list() : Promise.resolve(json([]));
      }));
      const view = render(ProjectsApp);
      await vi.advanceTimersByTimeAsync(100);
      expect(view.getByText("Failed to fetch")).toBeTruthy();

      list = () => Promise.resolve(json([project("1", "River", "translating")]));
      await vi.advanceTimersByTimeAsync(21000);
      expect(view.getByRole("heading", { name: "River" })).toBeTruthy();
      expect(view.queryByText("Failed to fetch")).toBeNull();

      list = () => Promise.resolve(json([project("1", "River", "translating"), project("2", "Coast", "ready")]));
      await vi.advanceTimersByTimeAsync(25000);
      expect(view.getByRole("heading", { name: "Coast" })).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows which translation waits for an agent and what to tell it", async () => {
    const waiting = { ...project("7", "Coast", "translating"), agent: { state: "waiting", last_activity_at: null } };
    vi.stubGlobal("fetch", vi.fn((url) => Promise.resolve(
      new Response(JSON.stringify(String(url).endsWith("/projects") ? [waiting, project("8", "River", "translating")] : []), {
        headers: { "Content-Type": "application/json" }
      })
    )));
    const writeText = vi.fn().mockResolvedValue();
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const view = render(ProjectsApp);

    await fireEvent.click(await view.findByRole("button", { name: "Waiting for an agent 1" }));
    expect(view.getByText("Waiting for an AI agent")).toBeTruthy();
    expect(view.getByText("No agent has taken it yet")).toBeTruthy();
    expect(view.queryByRole("heading", { name: "River" })).toBeNull();
    await fireEvent.click(view.getByRole("button", { name: "Copy message for your agent" }));
    expect(writeText.mock.calls[0][0]).toContain("project_id 7");
    expect(writeText.mock.calls[0][0]).toContain("carlina_job_list");
    expect(writeText.mock.calls[0][0]).not.toContain("carlina_translator_start");
  });
});
