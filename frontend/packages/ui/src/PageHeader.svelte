<script lang="ts">
  import type { Snippet } from "svelte";

  interface Props {
    title: string;
    description?: string;
    actions?: Snippet;
    /** Accepted for screens that were written for it; no longer shown. */
    eyebrow?: string;
  }

  let { title, description = "", actions }: Props = $props();
</script>

<header>
  <div class="heading">
    <h1>{title}</h1>
    {#if description}<p class="description">{description}</p>{/if}
  </div>
  {#if actions}
    <div class="actions">{@render actions()}</div>
  {/if}
</header>

<style>
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem 1.5rem;
    border-bottom: 1px solid var(--color-rule-strong);
    padding-bottom: 1rem;
  }

  .heading {
    max-width: 46rem;
  }

  h1 {
    margin: 0;
    font-family: var(--font-editorial);
    font-size: 1.6rem;
    font-weight: 500;
    line-height: 1.2;
  }

  .description {
    margin: 0.3rem 0 0;
    color: var(--color-ink-muted);
    font-size: 0.88rem;
    line-height: 1.5;
  }

  .actions {
    display: flex;
    flex: 0 0 auto;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.55rem;
  }

  @media (max-width: 42rem) {
    header {
      align-items: stretch;
      flex-direction: column;
    }

    .actions {
      justify-content: flex-start;
    }
  }
</style>
