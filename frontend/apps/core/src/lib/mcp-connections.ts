import type { FrontendApiClient } from "@carlina/sdk";

export interface McpConnection {
  key_id: string;
  label: string;
  status: string;
  scopes: string[];
  allowed_roots: string[];
  created_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface McpConnections {
  gateway: {
    enabled: boolean;
    ready: boolean;
    url: string | null;
    host: string | null;
    port: number | null;
  };
  scopes: string[];
  keys: McpConnection[];
}

export interface IssuedMcpConnection {
  key_id: string;
  raw_token: string;
  url: string;
  scopes: string[];
  allowed_roots: string[];
}

export function readMcpConnections(
  api: FrontendApiClient,
  signal?: AbortSignal,
): Promise<McpConnections> {
  return api.request<McpConnections>("/api/mcp/access", { cache: "no-store", signal });
}

export function createMcpConnection(
  api: FrontendApiClient,
  label: string,
  folder: string,
): Promise<IssuedMcpConnection> {
  return api.request<IssuedMcpConnection>("/api/mcp/access", {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      label: label.trim(),
      allowed_roots: folder.trim() ? [folder.trim()] : [],
    }),
  });
}

export function revokeMcpConnection(
  api: FrontendApiClient,
  keyId: string,
): Promise<{ key_id: string; status: "revoked" }> {
  return api.request(`/api/mcp/access/${encodeURIComponent(keyId)}`, {
    method: "DELETE",
    cache: "no-store",
  });
}

export interface McpClient {
  id: string;
  label: string;
  /** What to do with the setup text; none for a client without one. */
  instruction?: string;
  setup?: (url: string, token: string) => string;
}

// Checked against the clients' documentation and their own help in January 2027.
// Claude Desktop is missing because it cannot send a key to a local address.
export const MCP_CLIENTS: McpClient[] = [
  {
    id: "claude-code",
    label: "Claude Code",
    instruction:
      "Run this in a terminal. If Carlina is already set up there, first run “claude mcp remove --scope user carlina”:",
    setup: (url, token) =>
      `claude mcp add --transport http --scope user carlina "${url}" --header "Authorization: Bearer ${token}"`,
  },
  {
    id: "codex",
    label: "Codex",
    instruction: "Put this into the file ~/.codex/config.toml, in place of an earlier [mcp_servers.carlina], and start Codex again:",
    setup: (url, token) =>
      `[mcp_servers.carlina]\nurl = "${url}"\nhttp_headers = { "Authorization" = "Bearer ${token}" }`,
  },
  {
    id: "opencode",
    label: "OpenCode",
    instruction: "Run this in a terminal:",
    setup: (url, token) =>
      `opencode mcp add carlina --global --url "${url}" --header "Authorization=Bearer ${token}"`,
  },
  { id: "other", label: "Another client" },
];
