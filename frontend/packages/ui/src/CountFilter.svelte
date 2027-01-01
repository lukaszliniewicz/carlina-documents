<script lang="ts">
  interface Option {
    value: string;
    label: string;
    count: number;
  }

  interface Props {
    label: string;
    options: Option[];
    value: string;
    onchange: (value: string) => void;
  }

  let { label, options, value, onchange }: Props = $props();
</script>

<div class="count-filter" role="group" aria-label={label}>
  {#each options as option (option.value)}
    <button
      type="button"
      aria-pressed={option.value === value}
      onclick={() => onchange(option.value)}
    >
      {option.label} <span>{option.count}</span>
    </button>
  {/each}
</div>

<style>
  .count-filter {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
  }

  button {
    min-height: 2.25rem;
    border: 1px solid transparent;
    padding: 0.35rem 0.7rem;
    background: transparent;
    color: var(--color-ink-soft);
    cursor: pointer;
    font: inherit;
    font-size: 0.85rem;
  }

  button:hover {
    border-color: var(--color-rule-strong);
  }

  button:focus-visible {
    outline: 2px solid var(--color-clay);
    outline-offset: 1px;
  }

  button[aria-pressed="true"] {
    border-color: var(--color-rule-strong);
    background: var(--color-surface);
    color: var(--color-ink);
    font-weight: 600;
  }

  span {
    margin-left: 0.2rem;
    color: var(--color-ink-muted);
    font-variant-numeric: tabular-nums;
    font-weight: 400;
  }
</style>
