<script lang="ts">
  import type {
    FrontendBootstrap,
    FrontendNavigationItem,
  } from "@carlina/sdk";
  import { findAddonApplication } from "@carlina/sdk";
  import { Dialog, Icon, SearchField, type IconName } from "@carlina/ui";

  import { frontendApplication } from "../lib/application-profile.ts";
  import { navigationIcon } from "../lib/navigation-icon.ts";
  import { settingsSections } from "../lib/settings-sections.ts";
  import { listWork, matching, type FoundWork } from "../lib/work-search.ts";

  interface Entry {
    id: string;
    label: string;
    detail: string;
    icon: IconName;
    href?: string;
    componentId?: string;
    clientRoute: boolean;
  }

  interface Props {
    open: boolean;
    bootstrap: FrontendBootstrap;
    navigation: FrontendNavigationItem[];
    onclose: () => void;
    onopencomponent: (componentId: string) => void;
    onselect: (href: string, clientRoute: boolean) => void;
  }

  let {
    open,
    bootstrap,
    navigation,
    onclose,
    onopencomponent,
    onselect,
  }: Props = $props();

  const MOST_WORK = 20;

  let query = $state("");
  let selectedIndex = $state(0);
  let work = $state.raw<FoundWork[] | null>(null);
  let workComplete = $state(true);
  const searchId = "iarf-command-search";
  const resultsId = "iarf-command-results";

  const commands = $derived.by<Entry[]>(() => {
    const destinations = navigation.map((item) => ({
      id: `navigation:${item.id}`,
      label: item.label,
      detail: "",
      icon: navigationIcon(item.icon),
      href: item.href,
      clientRoute: item.client_route,
    }));
    const known = new Set(destinations.map((item) => item.href));
    const usable = (status: string) => ["active", "degraded"].includes(status);
    const workspaces = bootstrap.ui_contributions
      .filter((item) => usable(item.status) && item.routes.length > 0 && !known.has(item.routes[0]))
      .map((item) => ({
        id: `workspace:${item.id}`,
        label: item.title,
        detail: item.section || "Workspace",
        icon: "workspaces" as const,
        href: item.routes[0],
        clientRoute: Boolean(findAddonApplication(bootstrap, item.routes[0])),
      }));
    const settings = settingsSections(
      bootstrap.user.is_admin,
      frontendApplication(bootstrap).profile === "documents",
    ).map((item) => ({
      id: `settings:${item.id}`,
      label: item.label,
      detail: "Settings",
      icon: "settings" as const,
      href: item.href,
      clientRoute: true,
    }));
    const availableComponents = new Set(
      bootstrap.ui_components
        .filter(
          (component) =>
            usable(component.status) &&
            component.compatible &&
            Boolean(component.module_url),
        )
        .map((component) => component.id),
    );
    const tools = new Map<string, Entry>();
    for (const contribution of bootstrap.ui_contributions) {
      const componentId = contribution.component_id;
      if (
        !componentId ||
        !availableComponents.has(componentId) ||
        !usable(contribution.status) ||
        !contribution.entrypoint_kinds.some((kind) =>
          ["command_palette", "quick_access"].includes(kind),
        )
      ) {
        continue;
      }
      tools.set(componentId, {
        id: `component:${componentId}`,
        label: contribution.title,
        detail: contribution.section || "Tool",
        icon: "plus",
        componentId,
        clientRoute: true,
      });
    }
    return [...destinations, ...workspaces, ...tools.values(), ...settings];
  });

  const typed = $derived(query.trim());
  const foundWork = $derived(typed ? matching(work ?? [], typed) : []);
  const results = $derived<Entry[]>([
    ...foundWork.slice(0, MOST_WORK).map((item) => ({
      ...item,
      icon: item.id.startsWith("document:") ? "book" as const : "workspaces" as const,
      clientRoute: true,
    })),
    ...matching(commands, typed),
  ]);

  // The list can get shorter while it loads.
  $effect(() => {
    if (selectedIndex >= results.length) selectedIndex = Math.max(0, results.length - 1);
  });
  const searching = $derived(Boolean(typed) && work === null);

  $effect(() => {
    if (!open) return;
    query = "";
    selectedIndex = 0;
    queueMicrotask(() => document.getElementById(searchId)?.focus());
    const controller = new AbortController();
    void listWork(bootstrap, controller.signal).then((listed) => {
      if (controller.signal.aborted) return;
      work = listed.work;
      workComplete = listed.complete;
    });
    return () => controller.abort();
  });

  function search(value: string): void {
    query = value;
    selectedIndex = 0;
  }

  function activate(item: Entry): void {
    if (item.componentId) {
      onopencomponent(item.componentId);
    } else if (item.href) {
      onselect(item.href, item.clientRoute);
    }
    onclose();
  }

  function select(index: number): void {
    selectedIndex = Math.max(0, Math.min(results.length - 1, index));
    queueMicrotask(() =>
      document.getElementById(`${resultsId}-${selectedIndex}`)?.scrollIntoView({ block: "nearest" }),
    );
  }

  function handleKeys(event: KeyboardEvent): void {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      select(selectedIndex + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      select(selectedIndex - 1);
    } else if (event.key === "Enter") {
      const item = results[selectedIndex];
      if (item) {
        event.preventDefault();
        activate(item);
      }
    } else if (event.key === "Escape") {
      // The browser would only empty the field.
      event.preventDefault();
      onclose();
    }
  }
</script>

<Dialog {open} title="Find anything" {onclose} size="lg">
  <div class="command-palette">
    <SearchField
      id={searchId}
      value={query}
      label="Search documents, translations and pages"
      placeholder="Document, translation or page…"
      role="combobox"
      aria-expanded="true"
      aria-controls={resultsId}
      aria-activedescendant={results.length ? `${resultsId}-${selectedIndex}` : undefined}
      autocomplete="off"
      oninput={search}
      onkeydown={handleKeys}
    />

    <div class="results" id={resultsId} role="listbox" aria-label="Results">
      {#each results as item, index (item.id)}
        <button
          id={`${resultsId}-${index}`}
          type="button"
          tabindex="-1"
          class:selected={index === selectedIndex}
          role="option"
          aria-selected={index === selectedIndex}
          onmouseenter={() => (selectedIndex = index)}
          onclick={() => activate(item)}
        >
          <Icon name={item.icon} size={17} />
          <strong>{item.label}</strong>
          <small>{item.detail}</small>
        </button>
      {/each}
    </div>
    <p class="state" role="status">
      {#if searching}
        Looking through your documents…
      {:else if typed && !workComplete}
        Not all documents and translations could be searched.
      {:else if foundWork.length > MOST_WORK}
        {foundWork.length - MOST_WORK} more documents and translations match. Type more of the name.
      {:else if !results.length}
        Nothing matches “{typed}”.
      {/if}
    </p>
  </div>

  {#snippet footer()}
    <p class="key-guide">
      <span><kbd>↑</kbd><kbd>↓</kbd> move</span>
      <span><kbd>Enter</kbd> open</span>
      <span><kbd>Esc</kbd> close</span>
    </p>
  {/snippet}
</Dialog>

<style>
  .command-palette {
    display: grid;
    gap: 0.9rem;
  }

  .results {
    max-height: min(26rem, 50vh);
    overflow-y: auto;
  }

  .results button {
    width: 100%;
    min-height: 2.75rem;
    display: grid;
    grid-template-columns: auto minmax(0, auto) minmax(0, 1fr);
    align-items: center;
    gap: 0.75rem;
    border: 0;
    border-bottom: 1px solid var(--color-rule);
    padding: 0.4rem 0.75rem;
    background: transparent;
    color: var(--color-ink-muted);
    cursor: pointer;
    text-align: start;
  }

  .results button.selected {
    background: var(--color-clay-muted);
    box-shadow: inset 3px 0 0 var(--color-clay);
  }

  .results strong,
  .results small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .results strong {
    color: var(--color-ink);
    font-size: 0.9rem;
    font-weight: 600;
  }

  .results small {
    font-size: 0.78rem;
  }

  .state {
    margin: 0;
    color: var(--color-ink-muted);
    font-size: 0.85rem;
  }

  .state:empty {
    display: none;
  }

  .key-guide {
    width: 100%;
    display: flex;
    justify-content: flex-start;
    gap: 1rem;
    margin: 0;
    color: var(--color-ink-muted);
    font-size: 0.75rem;
  }

  .key-guide span {
    display: inline-flex;
    align-items: center;
    gap: 0.25rem;
  }

  kbd {
    border: 1px solid var(--color-rule);
    padding: 0.15rem 0.28rem;
    background: var(--color-surface);
    font-family: inherit;
    font-size: 0.75rem;
  }

  @media (pointer: coarse) {
    .key-guide {
      display: none;
    }
  }
</style>
