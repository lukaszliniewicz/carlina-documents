<script lang="ts">
  import Button from "./Button.svelte";

  interface Props {
    /** What the clipboard receives. */
    text: string;
    label?: string;
  }

  let { text, label = "Copy" }: Props = $props();

  let said = $state("");
  let refused = $state(false);
  let timer: ReturnType<typeof setTimeout> | undefined;

  $effect(() => () => clearTimeout(timer));

  async function copy() {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(text);
      refused = false;
      said = "Copied";
      timer = setTimeout(() => (said = ""), 2500);
    } catch {
      refused = true;
      said = "";
    }
  }

  function selectAll(field: HTMLTextAreaElement) {
    field.focus();
    field.select();
  }
</script>

<span class="copy">
  <Button variant="outline" size="sm" title={text} onclick={copy}>{said || label}</Button>
  <span class="sr-only" role="status">{said}</span>
  {#if refused}
    <textarea use:selectAll readonly rows="3" aria-label="Text to copy" value={text}></textarea>
  {/if}
</span>

<style>
  .copy {
    display: inline-grid;
    gap: 0.35rem;
    justify-items: start;
  }

  textarea {
    width: min(22rem, 80vw);
    border: 1px solid var(--color-rule-strong);
    padding: 0.4rem 0.5rem;
    color: var(--color-ink);
    background: var(--color-surface);
    font: inherit;
    font-size: 0.8rem;
  }

  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
</style>
