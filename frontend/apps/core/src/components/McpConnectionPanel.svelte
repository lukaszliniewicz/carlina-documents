<script lang="ts">
  import { onMount, onDestroy } from "svelte";
  import type { FrontendApiClient } from "@carlina/sdk";
  import { Badge, Button, Dialog } from "@carlina/ui";
  import {
    createMcpConnection,
    MCP_CLIENTS,
    readMcpConnections,
    revokeMcpConnection,
    type IssuedMcpConnection,
    type McpConnection,
    type McpConnections,
  } from "../lib/mcp-connections.ts";

  interface Props { api: FrontendApiClient; }
  let { api }: Props = $props();

  const FIRST_CALL_POLL_MS = 3000;
  const HIDDEN_KEY = "\u2022".repeat(12);

  let connections = $state<McpConnections | null>(null);
  let loading = $state(true);
  let busy = $state(false);
  let clientId = $state(MCP_CLIENTS[0]!.id);
  let label = $state(MCP_CLIENTS[0]!.label);
  let folder = $state("");
  let issued = $state<IssuedMcpConnection | null>(null);
  let reveal = $state(false);
  let revoking = $state<McpConnection | null>(null);
  let error = $state("");
  let notice = $state("");
  let disposed = false;
  let readController: AbortController | undefined;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;

  const ready = $derived(Boolean(connections?.gateway.ready && connections.gateway.url));
  const activeConnections = $derived(connections?.keys.filter((key) => key.status === "active") ?? []);
  const client = $derived(MCP_CLIENTS.find((item) => item.id === clientId) ?? MCP_CLIENTS[0]!);
  const issuedKey = $derived(activeConnections.find((key) => key.key_id === issued?.key_id));
  const connected = $derived(Boolean(issuedKey?.last_used_at));
  const setupText = $derived(
    issued && client.setup ? client.setup(issued.url, reveal ? issued.raw_token : HIDDEN_KEY) : "",
  );

  function message(cause: unknown, fallback: string): string {
    return cause instanceof Error ? cause.message : fallback;
  }

  function lastUsed(key: McpConnection): string {
    if (!key.last_used_at) return "Not used yet";
    const time = new Date(key.last_used_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    return `Last used ${time}`;
  }

  async function refresh({ quiet = false } = {}): Promise<void> {
    clearTimeout(pollTimer);
    readController?.abort();
    const controller = new AbortController();
    readController = controller;
    if (!quiet) loading = true;
    try {
      const result = await readMcpConnections(api, controller.signal);
      if (!disposed && !controller.signal.aborted) connections = result;
    } catch (cause) {
      if (!quiet && !disposed && !controller.signal.aborted) {
        error = message(cause, "Unable to read the connections.");
      }
    } finally {
      if (!disposed && !controller.signal.aborted) {
        loading = false;
        // The page says by itself when the new agent has called for the first time.
        if (issued && !connected) {
          pollTimer = setTimeout(() => void refresh({ quiet: true }), FIRST_CALL_POLL_MS);
        }
      }
    }
  }

  function chooseClient(id: string): void {
    const previous = client.label;
    clientId = id;
    if (!label.trim() || label === previous) label = client.label;
  }

  async function create(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy || !ready || !label.trim()) return;
    busy = true;
    error = "";
    notice = "";
    try {
      const result = await createMcpConnection(api, label, folder);
      if (disposed) return;
      issued = result;
      reveal = false;
    } catch (cause) {
      if (!disposed) error = message(cause, "Unable to create the connection.");
    } finally {
      // A lost response may still have created a key. Read back the list instead
      // of automatically retrying a write or losing a successfully issued token.
      if (!disposed) {
        await refresh();
        busy = false;
      }
    }
  }

  function forget(): void {
    issued = null;
    reveal = false;
    notice = "";
    clearTimeout(pollTimer);
  }

  async function revoke(): Promise<void> {
    const key = revoking;
    if (busy || !key) return;
    busy = true;
    error = "";
    try {
      await revokeMcpConnection(api, key.key_id);
      if (disposed) return;
      if (issued?.key_id === key.key_id) forget();
      await refresh();
    } catch (cause) {
      if (!disposed) error = message(cause, "Unable to revoke the connection.");
    } finally {
      if (!disposed) {
        revoking = null;
        busy = false;
      }
    }
  }

  async function copy(value: string, name: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      if (!disposed) notice = `${name} copied.`;
    } catch {
      if (!disposed) notice = "The browser did not allow copying. Show the key, select the text and copy it yourself.";
    }
  }

  onMount(() => { void refresh(); });
  onDestroy(() => {
    disposed = true;
    clearTimeout(pollTimer);
    readController?.abort();
    issued = null;
  });
</script>

<div class="agents">
  {#if error}<p class="error" role="alert">{error}</p>{/if}

  <section aria-labelledby="agent-address">
    <div class="heading">
      <h2 id="agent-address">Address</h2>
      <Badge tone={ready ? "success" : "neutral"}>
        {loading ? "Checking" : ready ? "Ready" : "Not running"}
      </Badge>
    </div>
    {#if ready}
      <div class="field-action">
        <input aria-label="Address for agents" value={connections!.gateway.url} readonly />
        <Button variant="outline" size="sm" onclick={() => void copy(connections!.gateway.url!, "Address")}>Copy address</Button>
      </div>
      <p>Agents on this computer reach Carlina here over MCP. Every agent needs a key of its own, which you get below.</p>
    {:else if !loading}
      <p>Carlina does not accept agents at the moment. If you switched this off, start Documents with <code>CARLINA_MCP_ENABLED=1</code> and check again.</p>
      <Button variant="outline" size="sm" disabled={busy} onclick={() => { error = ""; void refresh(); }}>Check again</Button>
    {/if}
  </section>

  {#if ready}
    <section aria-labelledby="agent-new">
      <h2 id="agent-new">{issued ? `Add Carlina to ${client.label}` : "Connect an agent"}</h2>
      <fieldset>
        <legend>Which agent?</legend>
        {#each MCP_CLIENTS as item (item.id)}
          <label class="choice">
            <input type="radio" name="mcp-client" value={item.id} checked={clientId === item.id} disabled={busy} onchange={() => chooseClient(item.id)} />
            {item.label}
          </label>
        {/each}
      </fieldset>

      {#if issued}
        {#if client.setup}
          <p>{client.instruction}</p>
          <pre aria-label={`Setup for ${client.label}`}><code>{setupText}</code></pre>
        {:else}
          <p>Enter the address above in your client, with this header:</p>
          <pre aria-label="Header for your client"><code>Authorization: Bearer {reveal ? issued.raw_token : HIDDEN_KEY}</code></pre>
        {/if}
        <div class="actions">
          {#if client.setup}
            <Button size="sm" onclick={() => void copy(client.setup!(issued!.url, issued!.raw_token), "Setup with the key")}>Copy with the key</Button>
          {/if}
          <Button variant="outline" size="sm" onclick={() => void copy(issued!.raw_token, "Key")}>Copy key only</Button>
          <Button variant="quiet" size="sm" aria-pressed={reveal} onclick={() => { reveal = !reveal; }}>{reveal ? "Hide key" : "Show key"}</Button>
        </div>
        <p>The key is shown only now. If you lose it, revoke this connection and create another one.</p>
        <p class="waiting" class:connected role="status">
          {#if connected}
            <strong>Connected.</strong> Now choose “My AI agent” when you import a document or create a translation.
          {:else}
            Waiting for the first call from {issuedKey?.label ?? client.label}…
          {/if}
        </p>
        <Button variant="outline" size="sm" onclick={forget}>{connected ? "Done" : "Close and forget the key"}</Button>
      {:else}
        <form onsubmit={create}>
          <div class="form-grid">
            <div>
              <label for="mcp-label">Name of the connection</label>
              <input id="mcp-label" bind:value={label} required maxlength="120" disabled={busy} autocomplete="off" />
            </div>
            <div>
              <label for="mcp-folder">Source folder <span>(optional)</span></label>
              <input id="mcp-folder" bind:value={folder} disabled={busy} placeholder="Full path of a folder on this computer" autocomplete="off" aria-describedby="mcp-folder-help" />
            </div>
          </div>
          <p id="mcp-folder-help">The agent can import files from this folder. Leave it empty if it should only work with documents that you import yourself.</p>
          <Button type="submit" disabled={busy || loading || !label.trim()}>{busy ? "Creating connection…" : "Create connection"}</Button>
        </form>
      {/if}
      <p class="notice" role="status">{notice}</p>
    </section>
  {/if}

  {#if activeConnections.length}
    <section aria-labelledby="agent-list">
      <h2 id="agent-list">Connected agents</h2>
      <p>Each of them can read and change the documents and translations of your account.</p>
      <ul>
        {#each activeConnections as key (key.key_id)}
          <li>
            <div>
              <strong>{key.label}</strong>
              <span>{lastUsed(key)}</span>
              <span>{key.allowed_roots.length ? `Imports from ${key.allowed_roots.join(", ")}` : "Imports no files itself"}</span>
            </div>
            <Button variant="quiet" size="sm" disabled={busy} aria-label={`Revoke ${key.label}`} onclick={() => { revoking = key; }}>Revoke</Button>
          </li>
        {/each}
      </ul>
    </section>
  {/if}
</div>

<Dialog
  open={Boolean(revoking)}
  title={`Revoke ${revoking?.label ?? "connection"}?`}
  onclose={() => { if (!busy) revoking = null; }}
  size="sm"
>
  <p>The agent can no longer read or send anything, even if it is in the middle of a book. What it has already sent stays.</p>
  {#snippet footer()}
    <Button variant="quiet" disabled={busy} onclick={() => { revoking = null; }}>Keep it</Button>
    <Button variant="danger" disabled={busy} onclick={() => void revoke()}>{busy ? "Revoking…" : "Revoke"}</Button>
  {/snippet}
</Dialog>

<style>
  .agents { display: grid; gap: 2rem; margin-block-start: 1.5rem; }
  section { min-width: 0; border-block-start: 1px solid var(--color-rule); padding-block-start: 1.25rem; }
  section:first-of-type { border-block-start: 0; padding-block-start: 0; }
  .heading { display: flex; align-items: center; gap: 0.75rem; }
  h2 { font-family: var(--font-editorial); font-size: 1.15rem; font-weight: 550; margin: 0 0 0.75rem; }
  p { color: var(--color-ink-muted); font-size: 0.85rem; line-height: 1.6; margin-block: 0.75rem; max-width: 47rem; }
  label { display: block; font-size: 0.78rem; font-weight: 650; margin-block-end: 0.4rem; }
  label span { color: var(--color-ink-muted); font-weight: 400; }
  fieldset { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; border: 0; margin: 0 0 1rem; padding: 0; }
  legend { font-size: 0.78rem; font-weight: 650; margin-block-end: 0.5rem; padding: 0; }
  .choice { display: inline-flex; align-items: center; gap: 0.45rem; font-size: 0.85rem; font-weight: 400; margin: 0; }
  input:not([type="radio"]) { width: 100%; min-width: 0; border: 1px solid var(--color-rule-strong); background: var(--color-surface); color: var(--color-ink); padding: 0.65rem; font: inherit; font-size: 0.85rem; }
  input:focus-visible { outline: 2px solid var(--color-clay); outline-offset: 2px; }
  pre { overflow-x: auto; border: 1px solid var(--color-rule); background: var(--color-surface); margin-block: 0.75rem; padding: 0.85rem; font-size: 0.8rem; line-height: 1.6; }
  .field-action, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem; }
  .field-action input { flex: 1 1 18rem; }
  .form-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 1rem; }
  .waiting { border-inline-start: 3px solid var(--color-rule-strong); padding-inline-start: 0.85rem; }
  .waiting.connected { border-color: var(--color-lichen); color: var(--color-ink); }
  .notice { min-height: 1.4em; margin-block-end: 0; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; align-items: center; justify-content: space-between; gap: 1rem; border-block-start: 1px solid var(--color-rule); padding-block: 0.75rem; }
  li div { min-width: 0; }
  li strong { display: block; font-size: 0.9rem; overflow-wrap: anywhere; }
  li span { display: block; color: var(--color-ink-muted); font-size: 0.8rem; overflow-wrap: anywhere; margin-block-start: 0.2rem; }
  .error { border-inline-start: 3px solid var(--color-danger); color: var(--color-danger); padding-inline-start: 0.85rem; }
  @media (max-width: 42rem) {
    .form-grid { grid-template-columns: minmax(0, 1fr); }
  }
</style>
