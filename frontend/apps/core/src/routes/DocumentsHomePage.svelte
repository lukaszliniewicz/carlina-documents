<script lang="ts">
  import { onMount } from "svelte";
  import {
    addonApplicationEnabled,
    shouldUseClientNavigation,
    type FrontendBootstrap,
  } from "@carlina/sdk";
  import { Icon, PageHeader } from "@carlina/ui";

  interface Props {
    bootstrap: Pick<FrontendBootstrap, "addons" | "feature_flags"> & Partial<Pick<FrontendBootstrap, "user">>;
    navigate: (href: string, clientRoute?: boolean, options?: { replace?: boolean }) => unknown;
  }

  let { bootstrap, navigate }: Props = $props();

  const LIBRARY = "/addons/doc_processor/";
  const library = $derived(bootstrap.addons.find((addon) => addon.id === "doc_processor"));
  const ready = $derived(Boolean(library && addonApplicationEnabled(library, bootstrap)));
  const steps = [
    {
      href: "/settings/addons", action: "Set up tools", title: "Document tools",
      text: "Activate Document Processor to import, repair and export documents, and Translator to translate them.",
    },
    {
      href: "/settings/agents", action: "Connect an AI agent", title: "An AI agent",
      text: "Claude Code, Codex or OpenCode can read and translate with its own model.",
    },
    {
      href: "/settings/models", action: "Open model settings", title: "Or a model",
      text: "Connect a model provider, and Carlina does the work itself.",
    },
  ];

  // Whoever has documents wants to see them, and not a page about them.
  onMount(() => {
    if (ready) navigate(LIBRARY, true, { replace: true });
  });

  function open(href: string, event: MouseEvent): void {
    if (!shouldUseClientNavigation(event)) return;
    event.preventDefault();
    navigate(href, true);
  }
</script>

{#if !ready}
  <div class="documents-setup">
    <PageHeader
      title="Set up Carlina"
      description="Your library appears here once the document tools are active."
    />
    <ol>
      {#each steps as step (step.href)}
        <li>
          <div>
            <h2>{step.title}</h2>
            <p>{step.text}</p>
          </div>
          <a href={step.href} onclick={(event) => open(step.href, event)}>
            {step.action} <Icon name="arrow-right" size={16} />
          </a>
        </li>
      {/each}
    </ol>
  </div>
{/if}

<style>
  .documents-setup {
    width: min(100% - 2 * clamp(1rem, 4vw, 3.5rem), 56rem);
    margin-inline: auto;
    padding-block: clamp(1.5rem, 3vw, 2.5rem);
  }

  ol {
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem 2rem;
    border-bottom: 1px solid var(--color-rule);
    padding-block: 1.1rem;
  }

  h2 {
    margin: 0;
    font-size: 1rem;
    font-weight: 600;
  }

  p {
    max-width: 36rem;
    margin: 0.25rem 0 0;
    color: var(--color-ink-muted);
    font-size: 0.9rem;
    line-height: 1.55;
  }

  a {
    display: inline-flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.4rem;
    color: var(--color-clay);
    font-size: 0.9rem;
    font-weight: 600;
    text-underline-offset: 0.25rem;
  }

  @media (max-width: 42rem) {
    li {
      align-items: flex-start;
      flex-direction: column;
    }
  }
</style>
