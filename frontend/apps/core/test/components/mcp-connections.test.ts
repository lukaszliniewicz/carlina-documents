import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FrontendApiClient, FrontendBootstrap } from "@carlina/sdk";
import McpConnectionPanel from "../../src/components/McpConnectionPanel.svelte";
import { MCP_CLIENTS } from "../../src/lib/mcp-connections.ts";
import AgentSettingsPage from "../../src/routes/settings/AgentSettingsPage.svelte";

const TOKEN = "synthetic-one-time-token";
const gateway = { enabled: true, ready: true, url: "http://127.0.0.1:5006/mcp", host: "127.0.0.1", port: 5006 };
const key = { key_id: "synthetic-key", label: "Claude Code", status: "active", scopes: [], allowed_roots: ["/tmp/Source \u017b\u00f3\u0142\u0107"], created_at: null, last_used_at: null as string | null, revoked_at: null };
const issuedAnswer = { ...key, url: gateway.url, raw_token: TOKEN };

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function client(request: ReturnType<typeof vi.fn>): FrontendApiClient {
  return { request } as unknown as FrontendApiClient;
}

function bootstrap(isAdmin: boolean): FrontendBootstrap {
  return { user: { id: "1", display_name: "Reader", is_admin: isAdmin } } as unknown as FrontendBootstrap;
}

describe("AI agents", () => {
  it("does not issue a key while Carlina accepts no agents", async () => {
    const request = vi.fn().mockResolvedValue({ gateway: { ...gateway, enabled: false, ready: false, url: null }, scopes: [], keys: [] });
    render(McpConnectionPanel, { api: client(request) });
    await screen.findByText("Not running");
    expect(screen.queryByRole("button", { name: "Create connection" })).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
    await fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  });

  it("gives a setup for the chosen agent, hides its key and forgets it on revoke", async () => {
    let active = false;
    const request = vi.fn(async (_path: string, init?: RequestInit) => {
      if (init?.method === "POST") { active = true; return issuedAnswer; }
      if (init?.method === "DELETE") { active = false; return { key_id: key.key_id, status: "revoked" }; }
      return { gateway, scopes: [], keys: active ? [key] : [] };
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const { container } = render(McpConnectionPanel, { api: client(request) });
    await screen.findByText("Ready");
    await fireEvent.input(screen.getByLabelText(/Source folder/), { target: { value: ` ${key.allowed_roots[0]} ` } });
    await fireEvent.click(screen.getByRole("button", { name: "Create connection" }));

    await screen.findByRole("heading", { name: "Add Carlina to Claude Code" });
    expect(request.mock.calls.find(([, init]) => init?.method === "POST")?.[1]?.body)
      .toBe(JSON.stringify({ label: "Claude Code", allowed_roots: key.allowed_roots }));
    expect(container.innerHTML).not.toContain(TOKEN);
    await fireEvent.click(screen.getByRole("button", { name: "Copy with the key" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(MCP_CLIENTS[0]!.setup!(gateway.url, TOKEN)));
    expect(MCP_CLIENTS[0]!.setup!(gateway.url, TOKEN)).toContain(` "${gateway.url}" `);
    await fireEvent.click(screen.getByLabelText("Codex"));
    expect(screen.getByLabelText("Setup for Codex").textContent).toContain("[mcp_servers.carlina]");
    await fireEvent.click(screen.getByRole("button", { name: "Show key" }));
    expect(screen.getByLabelText("Setup for Codex").textContent).toContain(TOKEN);

    await fireEvent.click(screen.getByRole("button", { name: "Revoke Claude Code" }));
    const question = screen.getByRole("dialog", { name: "Revoke Claude Code?" });
    expect(request.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
    await fireEvent.click(within(question).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(container.innerHTML).not.toContain(TOKEN));
    expect(screen.queryByRole("heading", { name: "Connected agents" })).toBeNull();
  });

  it("keeps a connection when the question is answered with no", async () => {
    const request = vi.fn().mockResolvedValue({ gateway, scopes: [], keys: [key] });
    render(McpConnectionPanel, { api: client(request) });
    await fireEvent.click(await screen.findByRole("button", { name: "Revoke Claude Code" }));
    await fireEvent.click(screen.getByRole("button", { name: "Keep it" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("notices the first call of the new agent", async () => {
    vi.useFakeTimers();
    let used: string | null = null;
    const request = vi.fn(async (_path: string, init?: RequestInit) => init?.method === "POST"
      ? issuedAnswer
      : { gateway, scopes: [], keys: [{ ...key, last_used_at: used }] });
    render(McpConnectionPanel, { api: client(request) });
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByText("Not used yet")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Create connection" }));
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByText(/Waiting for the first call from Claude Code/)).toBeTruthy();
    used = "2026-12-31T10:00:00Z";
    await vi.advanceTimersByTimeAsync(3000);
    expect(screen.getByText("Connected.")).toBeTruthy();
    expect(screen.getByText(/^Last used/)).toBeTruthy();
    const calls = request.mock.calls.length;
    await vi.advanceTimersByTimeAsync(9000);
    expect(request).toHaveBeenCalledTimes(calls);
  });

  it("reads back a failed write without automatically issuing another key", async () => {
    let postCalls = 0;
    const request = vi.fn(async (_path: string, init?: RequestInit) => {
      if (init?.method === "POST") { postCalls++; throw new Error("This source folder was not found on this computer."); }
      return { gateway, scopes: [], keys: postCalls ? [key] : [] };
    });
    render(McpConnectionPanel, { api: client(request) });
    await screen.findByText("Ready");
    await fireEvent.click(screen.getByRole("button", { name: "Create connection" }));
    await screen.findByText("This source folder was not found on this computer.");
    await screen.findByRole("button", { name: "Revoke Claude Code" });
    expect(postCalls).toBe(1);
    expect(screen.queryByRole("button", { name: "Show key" })).toBeNull();
  });

  it("keeps connection management behind the administrator role", async () => {
    const request = vi.fn();
    render(AgentSettingsPage, { api: client(request), bootstrap: bootstrap(false) });
    expect(screen.getByText("An administrator has to connect agents to this account.")).toBeTruthy();
    expect(request).not.toHaveBeenCalled();
  });
});
