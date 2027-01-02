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
    if (url === settings.actions.models_url) return [];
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

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/** A page whose server has one endpoint after it was added, and remembers what is used. */
async function openWithEndpoint(offers: () => unknown, refused = "") {
  const endpoint = provider("custom_u1_stub", "openai_compatible", {
    id: 7, name: "Local stub", model_count: 0, active_model_count: 0,
    permissions: { add_connection: true, add_model: true, delete_provider: true, sync_models: true },
    actions: { detail_url: "", connections_url: "", models_url: "/offers", delete_url: "/providers/7", sync_url: "/sync" },
  });
  const calls: { url: string; method: string; body: Record<string, unknown> | null }[] = [];
  let added = false;
  const used: (typeof model)[] = [];
  const request = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method) {
      calls.push({ url, method: init.method, body: init.body ? JSON.parse(String(init.body)) : null });
      if (url === "/endpoints") { added = true; return { provider: { id: 7 } }; }
      if (url.endsWith("activate-discovered-model")) {
        const { model_id, display_name } = calls.at(-1)!.body as Record<string, string>;
        if (model_id === refused) throw new Error("The server said no.");
        used.push({
          ...model, db_id: 70 + used.length, id: model_id, name: display_name,
          permissions: { ...model.permissions, toggle_active: true, toggle_capabilities: true, delete: true },
          actions: { ...model.actions, toggle_active_url: "/toggle/active", toggle_vision_url: "/toggle/vision", delete_url: "/models/70" } as never,
        });
      }
      return {};
    }
    if (url === "/offers") return offers();
    if (url.endsWith("/providers/7")) return { provider: endpoint, connections: [], models: used, model_total: used.length };
    if (url.includes("/providers/")) return { provider: provider("first", "native"), connections: [], models: [], model_total: 0 };
    return {
      permissions: { manage_global: false, share_credentials: false },
      summary: { providers: 1, connected_providers: 0, connections: 0, active_models: 1, routing_models: 1, delegations: 0 },
      providers: [provider("first", "native", { name: "First" }), ...(added ? [endpoint] : [])],
      routing: { defaults: {}, models: [], can_manage_defaults: false },
      image_detail: { configs: {}, allowed_values: ["auto"] },
      links: { sharing: "", preferences: "", create_connection: "/keys", create_endpoint: "/endpoints", create_model: "/models" },
      limits: { connections_per_provider: 100, models_per_provider: 200, models_per_category: 100 },
    };
  });
  render(ModelSettingsPage, { props: { api: { request }, bootstrap: { user: { is_admin: true } }, route: "/settings/models?provider=1" } } as never);
  await fireEvent.click((await screen.findAllByRole("button", { name: "Add endpoint" }))[0]);
  const form = await dialog(/Add OpenAI-compatible endpoint/);
  await fireEvent.input(form.getByLabelText("Display name"), { target: { value: "Local stub" } });
  await fireEvent.input(form.getByLabelText("API base URL"), { target: { value: "http://localhost:8000/v1" } });
  await fireEvent.click(form.getByRole("button", { name: "Add endpoint" }));
  return calls;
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
  const limit = form.getByLabelText(/Input token limit override/) as HTMLInputElement;
  await fireEvent.input(limit, { target: { value: "1.5" } });
  await fireEvent.click(form.getByRole("button", { name: /Save/ }));
  expect(limit.validity.stepMismatch).toBe(true);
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

it("tells offered models of one name apart and keeps the search that found few", async () => {
  const offers = Array.from({ length: 13 }, (_, index) => (
    { db_id: null as number | null, id: `custom_u1_stub/maker-${index}/reader`, name: "reader", model_type: "chat" }
  ));
  await openWithEndpoint(() => offers);
  const search = await screen.findByRole("searchbox", { name: "Search offered models" });
  await fireEvent.input(search, { target: { value: "maker-12" } });
  expect(screen.getAllByRole("checkbox", { name: /reader/ })).toHaveLength(1);
  await fireEvent.click(screen.getByRole("checkbox", { name: "reader maker-12/reader" }));
  offers[12]!.db_id = 40;
  await fireEvent.click(screen.getByRole("button", { name: "Use this model" }));
  await screen.findByText("reader can be used now.");
  expect(await screen.findByRole("searchbox", { name: "Search offered models" })).toBeTruthy();
  expect(screen.queryByRole("checkbox", { name: /reader/ })).toBeNull();
});

it("leads from a new endpoint to its models and uses the ticked ones", async () => {
  const offers = [
    { db_id: null, id: "custom_u1_stub/reader", name: "reader", model_type: "chat" },
    { db_id: null, id: "custom_u1_stub/embed", name: "embed", model_type: "embedding" },
  ];
  const calls = await openWithEndpoint(() => offers);
  await fireEvent.click(await screen.findByRole("checkbox", { name: "reader" }));
  expect(screen.getByRole("heading", { name: "Local stub" })).toBeTruthy();
  expect(screen.getByText("No models yet")).toBeTruthy();
  await fireEvent.click(screen.getByRole("button", { name: "Use this model" }));

  expect(await screen.findByText("reader can be used now.")).toBeTruthy();
  expect(await screen.findByRole("heading", { name: "reader" })).toBeTruthy();
  expect(calls.filter((call) => call.url.includes("discovered"))).toEqual([{
    url: "/api/llm/activate-discovered-model", method: "POST",
    body: { provider_id: 7, model_id: "custom_u1_stub/reader", display_name: "reader", model_type: "chat", is_active: true },
  }]);

  // What can be taken back does not ask.
  await fireEvent.click(screen.getByRole("button", { name: "Deactivate reader" }));
  await waitFor(() => expect(calls.at(-1)?.url).toBe("/toggle/active"));
  expect(screen.queryByRole("dialog")).toBeNull();
  await settle();

  // A deletion does, and the endpoint has the name that the reader gave it.
  await fireEvent.click(screen.getByRole("button", { name: "Delete endpoint" }));
  const question = await dialog(/Delete Local stub/);
  const confirm = question.getByRole("button", { name: "Delete endpoint" }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  await fireEvent.input(question.getByRole("textbox"), { target: { value: "Local stub" } });
  await fireEvent.click(confirm);
  await waitFor(() => expect(calls.at(-1)).toMatchObject({ url: "/providers/7", method: "DELETE" }));
});

it("keeps what could not be added in view, and ticked", async () => {
  const used: string[] = [];
  const calls = await openWithEndpoint(() => ["reader", "writer"].map((name, index) => (
    { db_id: used.includes(name) ? index + 1 : null, id: name, name, model_type: "chat" }
  )), "writer");
  await fireEvent.click(await screen.findByRole("checkbox", { name: "reader" }));
  await fireEvent.click(screen.getByRole("checkbox", { name: "writer" }));
  used.push("reader");
  await fireEvent.click(screen.getByRole("button", { name: "Use 2 models" }));

  expect(await screen.findByText("reader can be used now.")).toBeTruthy();
  expect((await screen.findByRole("alert")).textContent).toBe("writer could not be added. The server said no.");
  expect((await screen.findByRole("checkbox", { name: "writer" }) as HTMLInputElement).checked).toBe(true);
  expect(screen.queryByRole("checkbox", { name: "reader" })).toBeNull();
  expect(calls.filter((call) => call.url.includes("discovered"))).toHaveLength(2);
});

it("keeps an image choice that is not saved yet when the page is read again", async () => {
  await open(provider("custom", "native"));
  await fireEvent.click(screen.getByRole("button", { name: /^Models/ }));
  const choice = () => screen.getByRole("combobox", { name: /Image detail policy/ }) as HTMLSelectElement;
  await fireEvent.change(choice(), { target: { value: "auto" } });
  await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await screen.findByText("Model and connection state refreshed.");
  expect(choice().value).toBe("auto");
  expect(screen.getByRole("button", { name: "Save image policies" })).toBeTruthy();
});

it("says why an endpoint shows no models and asks it again", async () => {
  let reachable = false;
  await openWithEndpoint(() => {
    if (!reachable) throw new Error("The server did not answer.");
    return [];
  });
  expect((await screen.findByRole("alert")).textContent).toBe("The server did not answer.");
  reachable = true;
  await fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Local stub answered, but it offers no models.")).toBeTruthy();
});

it("tells an empty list from filters that fit nothing", async () => {
  await open(provider("custom", "native"));
  await fireEvent.click(screen.getByRole("button", { name: /^Models/ }));
  await fireEvent.input(await screen.findByPlaceholderText(/^Search model/), { target: { value: "nothing like it" } });
  expect(await screen.findByText("No models match")).toBeTruthy();
  await fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(screen.getByRole("heading", { name: "Model" })).toBeTruthy();
});

it("asks the server when it listed only a part of the models", async () => {
  const settings = provider("openai", "native", { model_count: 900 });
  const asked: string[] = [];
  const request = vi.fn(async (url: string) => {
    if (url.includes("/providers/")) {
      asked.push(url.split("?")[1] ?? "");
      const found = url.includes("q=")
        ? [{ ...model, db_id: 11, id: "openai/rare", name: "Rare" }]
        : [model];
      return { provider: settings, connections: [], models: found, model_total: url.includes("q=") ? 1 : 900 };
    }
    return {
      permissions: { manage_global: false, share_credentials: false },
      summary: { providers: 1, connected_providers: 0, connections: 0, active_models: 1, routing_models: 1, delegations: 0 },
      providers: [settings], routing: { defaults: {}, models: [model], can_manage_defaults: false },
      image_detail: { configs: {}, allowed_values: ["auto"] },
      links: { sharing: "", preferences: "", create_connection: "/keys", create_endpoint: "", create_model: "/models" },
      limits: { connections_per_provider: 100, models_per_provider: 200, models_per_category: 100 },
    };
  });
  render(ModelSettingsPage, { props: { api: { request }, bootstrap: { user: { is_admin: false } }, route: "" } } as never);

  await fireEvent.click(await screen.findByRole("button", { name: /^Models/ }));
  const search = await screen.findByRole("searchbox", { name: "Search models" });
  await fireEvent.input(search, { target: { value: "rare" } });
  expect(await screen.findByText("Rare")).toBeTruthy();
  await fireEvent.input(search, { target: { value: "" } });
  await waitFor(() => expect(asked).toEqual(["", "q=rare", ""]));
});
