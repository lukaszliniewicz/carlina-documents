<script lang="ts">
  import { createEventDispatcher } from "svelte";
  import { replaceTextRuns, textRuns, type TextRun } from "../lib/semanticHtml";

  export let original = "";
  export let html = "";
  export let label = "Edit text";
  export let removed = false;
  const dispatch = createEventDispatcher<{ change: string }>();
  let lastHtml: string | null = null;
  let lastOriginal: string | null = null;
  let runs: TextRun[] = [];

  $: if (html !== lastHtml || original !== lastOriginal) {
    lastHtml = html;
    lastOriginal = original;
    runs = textRuns(original, html);
  }

  function change(index: number, value: string) {
    runs[index].text = value;
    lastHtml = replaceTextRuns(original, runs.map((run) => run.text));
    dispatch("change", lastHtml);
  }
</script>

<div class="dp-text-runs">
  {#each runs as run, index}
    <label>
      {#if run.context}<small>{run.context}</small>{/if}
      <textarea aria-label={runs.length === 1 ? label : `${label}, part ${index + 1}${run.context ? ` (${run.context})` : ""}`} rows={run.text.length > 160 ? 3 : 1} value={run.text} on:input={(event) => change(index, event.currentTarget.value)}></textarea>
    </label>
  {/each}
  {#if removed}<small role="status">This paragraph is empty now. Saving removes it.</small>{/if}
  {#if !runs.length}<small>No text to correct in this block.</small>{/if}
</div>

<style>
  .dp-text-runs { display:grid; gap:.4rem; width:100%; }
  label { display:grid; gap:.2rem; }
  small { color:var(--color-ink-muted,#667); }
  textarea { width:100%; min-height:2.5rem; resize:vertical; box-sizing:border-box; font:inherit; line-height:1.5; padding:.55rem; color:inherit; background:var(--color-surface,#fff); border:1px solid var(--color-rule,#ccc); }
</style>
