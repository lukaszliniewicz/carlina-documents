<script lang="ts">
  import { onDestroy } from "svelte";
  import type { FrontendApiClient, FrontendModelProvider } from "@carlina/sdk";
  import { Button, SearchField } from "@carlina/ui";

  interface OfferedModel {
    /** The record in Carlina; null for a model that is not in use yet. */
    db_id: number | null;
    id: string;
    name: string;
    model_type: string;
  }

  interface Props {
    api: FrontendApiClient;
    provider: FrontendModelProvider;
    onadded: (names: string[]) => void | Promise<void>;
  }

  let { api, provider, onadded }: Props = $props();

  const SEARCH_FROM = 12;

  let offers = $state<OfferedModel[] | null>(null);
  let chosen = $state<string[]>([]);
  let query = $state("");
  let problem = $state("");
  /** Why a model could not be added; it stays when the list is read again. */
  let refusal = $state("");
  let adding = $state(false);
  let controller: AbortController | undefined;

  const unused = $derived((offers ?? []).filter((model) => model.db_id === null));
  const shown = $derived(
    unused.filter((model) => model.id.toLowerCase().includes(query.trim().toLowerCase())),
  );

  $effect(() => {
    void load(provider.actions.models_url);
  });
  onDestroy(() => controller?.abort());

  async function load(url: string): Promise<void> {
    controller?.abort();
    const mine = new AbortController();
    controller = mine;
    offers = null;
    problem = "";
    try {
      const answer = await api.request<OfferedModel[]>(url, { signal: mine.signal });
      if (mine.signal.aborted) return;
      offers = answer;
      const offered = answer.filter((model) => model.db_id === null).map((model) => model.id);
      chosen = chosen.filter((id) => offered.includes(id));
    } catch (reason) {
      if (mine.signal.aborted) return;
      problem = reason instanceof Error ? reason.message : "The endpoint did not answer.";
    }
  }

  /** As the endpoint calls it, without the name that Carlina gives the endpoint. */
  function identifier(model: OfferedModel): string {
    return model.id.slice(model.id.indexOf("/") + 1);
  }

  function toggle(id: string): void {
    chosen = chosen.includes(id) ? chosen.filter((item) => item !== id) : [...chosen, id];
  }

  async function add(): Promise<void> {
    if (adding || !chosen.length) return;
    adding = true;
    refusal = "";
    const added: string[] = [];
    let current = "";
    try {
      for (const model of unused.filter((item) => chosen.includes(item.id))) {
        current = model.name;
        await api.request("/api/llm/activate-discovered-model", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            provider_id: provider.id,
            model_id: model.id,
            display_name: model.name,
            model_type: model.model_type,
            is_active: true,
          }),
        });
        added.push(model.name);
      }
    } catch (reason) {
      refusal = `${current} could not be added. ${reason instanceof Error ? reason.message : ""}`.trim();
    } finally {
      adding = false;
    }
    if (added.length) await onadded(added);
  }
</script>

<section class="offers" aria-labelledby="endpoint-offers">
  <h4 id="endpoint-offers">Offered by this endpoint</h4>
  {#if problem || refusal}<p class="problem" role="alert">{problem || refusal}</p>{/if}
  {#if offers === null}
    {#if problem}
      <Button variant="outline" size="sm" onclick={() => void load(provider.actions.models_url)}>Try again</Button>
    {:else}
      <p role="status">Asking {provider.name} for its models…</p>
    {/if}
  {:else if !offers.length}
    <p>{provider.name} answered, but it offers no models.</p>
  {:else if !unused.length}
    <p>Everything that {provider.name} offers is in the list of models.</p>
  {:else}
    <p>Tick the models that you want to use.</p>
    {#if query || unused.length > SEARCH_FROM}
      <SearchField value={query} placeholder="Find a model…" label="Search offered models" oninput={(value) => (query = value)} />
    {/if}
    <ul>
      {#each shown as model (model.id)}
        <li>
          <label>
            <input type="checkbox" checked={chosen.includes(model.id)} disabled={adding} onchange={() => toggle(model.id)} />
            <span>
              {model.name}
              {#if identifier(model) !== model.name}<small>{identifier(model)}</small>{/if}
              {#if model.model_type === "embedding"}<small>embedding</small>{/if}
            </span>
          </label>
        </li>
      {/each}
    </ul>
    <Button size="sm" disabled={adding || !chosen.length} onclick={() => void add()}>
      {adding ? "Adding…" : chosen.length > 1 ? `Use ${chosen.length} models` : "Use this model"}
    </Button>
  {/if}
</section>

<style>
  .offers { border: 1px solid var(--color-rule); background: var(--color-surface); margin: 1rem; padding: 1rem 1.15rem; }
  h4 { font-size: 0.9rem; margin: 0 0 0.35rem; }
  p { color: var(--color-ink-muted); font-size: 0.8rem; line-height: 1.55; margin-block: 0.35rem 0.75rem; }
  ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 17rem), 1fr)); gap: 0.15rem 1rem; list-style: none; margin: 0.5rem 0 0.9rem; max-height: 19rem; overflow: auto; padding: 0; }
  label { display: flex; align-items: center; gap: 0.5rem; font-size: 0.82rem; min-height: 2rem; overflow-wrap: anywhere; }
  small { color: var(--color-ink-muted); margin-inline-start: 0.35rem; }
  .problem { border-inline-start: 3px solid var(--color-danger); color: var(--color-danger); padding-inline-start: 0.75rem; }
</style>
