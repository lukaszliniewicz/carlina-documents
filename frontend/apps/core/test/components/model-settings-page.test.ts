import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { beforeEach, expect, it, vi } from "vitest";

import ModelSettingsPage from "../../src/routes/settings/ModelSettingsPage.svelte";

beforeEach(() => { Element.prototype.scrollIntoView = vi.fn(); });

function provider(key: string, kind: string, overrides = {}) {
  return {
    id: 1, key, name: "Provider", scope: "personal", scope_label: "Personal", kind, kind_label: "",
    discovery: "manual", discovery_label: "Manual", status: "ready", status_label: "Ready",
    connection_count: 0, active_connection_count: 0, model_count: 1, active_model_count: 1,
    requires_endpoint: false, supports_custom_models: true, supports_discovery: false,
    permissions: { add_connection: true, add_model: true, delete_provider: false, sync_models: false },
    actions: { detail_url: "", connections_url: "", models_url: "", delete_url: "", sync_url: "" },
    ...overrides,
  };
}

const model = {
  db_id: 10, id: "provider/model", name: "Model", provider_id: 1, provider_name: "Provider",
  scope: "personal", scope_label: "Personal", active: true, manual: true, type: "chat", context_window: null,
  capabilities: { vision: true, pdf: false, reasoning: false, audio: false, reasoning_levels: [] },
  embedding: { default_dimensions: null, supports_mrl: false, prefix_style: "none", has_custom_query_prefix: false, has_custom_passage_prefix: false },
  costs: { input: null, cached_input: null, output: null },
  permissions: { edit: true, delete: false, toggle_active: false, toggle_capabilities: false },
  actions: { update_url: "/models/10" },
  updated_at: null,
};

async function open(settings: ReturnType<typeof provider>) {
  const sent: { url: string; body: Record<string, unknown> }[] = [];
  const request = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.body) {
      sent.push({ url, body: JSON.parse(String(init.body)) });
      return {};
    }
    if (url.includes("/providers/")) return { provider: settings, connections: [], models: [model] };
    return {
      permissions: { manage_global: false, share_credentials: false },
      summary: { providers: 1, connected_providers: 0, connections: 0, active_models: 1, routing_models: 1, delegations: 0 },
      providers: [settings],
      routing: { defaults: {}, models: [model], can_manage_defaults: false },
      image_detail: { configs: {}, allowed_values: ["auto"] },
      links: { sharing: "", preferences: "", create_connection: "/keys", create_endpoint: "", create_model: "/models" },
      limits: { connections_per_provider: 100, models_per_provider: 200, models_per_category: 100 },
    };
  });
  render(ModelSettingsPage, { props: { api: { request }, bootstrap: { user: { is_admin: false } }, route: "" } } as never);
  await screen.findAllByRole("button", { name: "Add connection" });
  return sent;
}

const dialog = async (name: RegExp) => within(await screen.findByRole("dialog", { name }));

it("saves a token limit that was typed, and clears it again", async () => {
  const sent = await open(provider("custom", "openai_compatible"));
  const edit = async () => {
    await fireEvent.click(screen.getByRole("button", { name: /^Models/ }));
    await fireEvent.click(await screen.findByRole("button", { name: "Edit Model" }));
    return dialog(/Edit model/);
  };
  let form = await edit();
  await fireEvent.input(form.getByLabelText(/Input token limit override/), { target: { value: "200000" } });
  await fireEvent.click(form.getByRole("button", { name: /Save/ }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ url: "/models/10", body: { max_input_tokens_override: 200000, max_output_tokens_override: null } });

  form = await edit();
  await fireEvent.input(form.getByLabelText(/Output token limit override/), { target: { value: "5" } });
  await fireEvent.input(form.getByLabelText(/Output token limit override/), { target: { value: "" } });
  await fireEvent.click(form.getByRole("button", { name: /Save/ }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].body.max_output_tokens_override).toBeNull();

  form = await edit();
  await fireEvent.input(form.getByLabelText(/Input token limit override/), { target: { value: "1.5" } });
  await fireEvent.click(form.getByRole("button", { name: /Save/ }));
  expect((await form.findByRole("alert")).textContent).toContain("positive whole number");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(sent).toHaveLength(2);
});

it.each([
  ["openai", "native", {}, "Enter the API key."],
  ["vertex_ai", "native", { requires_endpoint: true }, "Paste the service-account JSON."],
  ["vllm", "openai_compatible", {}, null],
])("asks for a missing %s key unless the endpoint may have none", async (key, kind, overrides, message) => {
  const sent = await open(provider(key, kind, overrides));
  await fireEvent.click(screen.getAllByRole("button", { name: "Add connection" })[0]);
  const form = await dialog(/Connect/);
  await fireEvent.input(form.getByLabelText("Connection name"), { target: { value: "Primary" } });
  if (key === "vertex_ai") await fireEvent.input(form.getByLabelText("Google Cloud project"), { target: { value: "project" } });
  await fireEvent.click(form.getByRole("button", { name: "Add connection" }));
  if (message) {
    expect((await form.findByRole("alert")).textContent).toBe(message);
    expect(sent).toHaveLength(0);
  } else {
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ url: "/keys", body: { api_key: "not-required" } });
  }
});

it("shows the models of the provider that was chosen last", async () => {
  const answers = new Map<string, (value: unknown) => void>();
  const first = provider("first", "openai_compatible", { id: 1, name: "First" });
  const second = provider("second", "openai_compatible", { id: 2, name: "Second" });
  const third = provider("third", "openai_compatible", { id: 3, name: "Third" });
  const details = (settings: typeof first) => ({
    provider: settings, connections: [],
    models: [{ ...model, db_id: settings.id * 10, name: `Model of ${settings.name}` }],
  });
  const request = vi.fn(async (url: string) => {
    if (url.endsWith("/providers/1")) return details(first);
    if (url.includes("/providers/")) return new Promise((resolve) => answers.set(url.slice(-1), resolve));
    return {
      permissions: { manage_global: false, share_credentials: false },
      summary: { providers: 3, connected_providers: 0, connections: 0, active_models: 1, routing_models: 1, delegations: 0 },
      providers: [first, second, third],
      routing: { defaults: {}, models: [], can_manage_defaults: false },
      image_detail: { configs: {}, allowed_values: ["auto"] },
      links: { sharing: "", preferences: "", create_connection: "/keys", create_endpoint: "", create_model: "/models" },
      limits: { connections_per_provider: 100, models_per_provider: 200, models_per_category: 100 },
    };
  });
  render(ModelSettingsPage, { props: { api: { request }, bootstrap: { user: { is_admin: false } }, route: "" } } as never);
  await fireEvent.click(await screen.findByRole("button", { name: /^Models/ }));
  await fireEvent.click(screen.getByRole("button", { name: /Second/ }));
  await fireEvent.click(screen.getByRole("button", { name: /Third/ }));
  answers.get("3")!(details(third));
  await screen.findByText("Model of Third");
  answers.get("2")!(details(second));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.getByText("Model of Third")).toBeTruthy();
  expect(screen.queryByText("Model of Second")).toBeNull();
});
