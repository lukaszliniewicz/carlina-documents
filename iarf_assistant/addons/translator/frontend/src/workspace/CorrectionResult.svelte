<script>
  import { REVIEW_FLAG_KIND_LABELS } from "./review-flag-kinds.js";

  export let result = null;
  export let onNavigate = () => {};
  export let onDismiss = () => {};

  const MERGE_OUTCOMES = {
    joined: "Their translations were joined. Read across the join before approving it.",
    mid_sentence: "The first block ended mid-sentence, so the merged block will be translated again. The earlier translations are shown on it for reference.",
    part_untranslated: "One or both parts had no translation, so the merged block will be translated again. Any earlier translation is shown on it for reference.",
    validation_failed: "Their translations could not be joined safely, so the merged block will be translated again. The earlier translations are shown on it for reference."
  };
  const FLAG_STATES = { open: "open", resolved: "resolved", dismissed: "dismissed" };

  function plural(count, singular, pluralForm = `${singular}s`) {
    return `${count} ${count === 1 ? singular : pluralForm}`;
  }

  function quoted(text) {
    const value = String(text || "").trim();
    return value ? `“${value}”` : "";
  }

  function heading(action, order) {
    if (action === "merge_previous") return `Blocks ${order - 1} and ${order} are now block ${order - 1}.`;
    if (action === "merge_next") return `Blocks ${order} and ${order + 1} are now block ${order}.`;
    return `Block ${order} is excluded from translation.`;
  }

  function carriedSummary(counts) {
    if (!counts) return "";
    const parts = [];
    if (counts.reader_notes) parts.push(plural(counts.reader_notes, "reader note"));
    if (counts.flags) parts.push(plural(counts.flags, "flag"));
    if (counts.glossary_concepts) {
      const relocked = Number(counts.glossary_relocked) || 0;
      parts.push(`${plural(counts.glossary_concepts, "glossary term")}${relocked ? ` (${relocked} locked again)` : ""}`);
    }
    if (counts.glossary_suggestions) parts.push(plural(counts.glossary_suggestions, "reviewer suggestion"));
    if (!parts.length) return "";
    const last = parts.pop();
    return `Carried over: ${parts.length ? `${parts.join(", ")} and ${last}` : last}.`;
  }

  function knownOrder(order) {
    return Number.isInteger(order) && order > 0;
  }

  // A record that can no longer be read keeps only its identity, so every
  // display field is optional.
  function leftBehindLabel(item) {
    const where = knownOrder(item.block_order) ? ` on block ${item.block_order}` : "";
    if (item.kind === "flag") {
      const kind = REVIEW_FLAG_KIND_LABELS[item.flag_kind];
      const state = FLAG_STATES[item.state] ? `, ${FLAG_STATES[item.state]}` : "";
      return `${kind ? `${kind} flag` : "Flag"}${where}${state}`;
    }
    return `Reader note${where}`;
  }

  $: action = result?.action || "";
  $: order = Math.max(1, Number(result?.blockOrder) || 1);
  $: carried = result?.carried || null;
  $: mergeOutcome = action === "exclude" ? "" : MERGE_OUTCOMES[carried?.merged_target?.reason] || "";
  $: carriedLine = carriedSummary(carried?.counts);
  $: reanchored = Array.isArray(carried?.reanchored_reader_notes) ? carried.reanchored_reader_notes : [];
  $: leftBehind = Array.isArray(carried?.not_carried) ? carried.not_carried : [];
  $: leftBehindTotal = Math.max(leftBehind.length, Number(carried?.not_carried_total) || 0);
</script>

{#if result}
  <section class="correction-result" role="status" aria-label="Block structure changed">
    <header>
      <p class="title">{heading(action, order)}</p>
      <button type="button" class="dismiss" aria-label="Dismiss this summary" title="Dismiss" on:click={onDismiss}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
    </header>
    {#if action === "exclude"}
      <p>Its source stays in the document but is left out of the translation and its export.</p>
    {:else if mergeOutcome}
      <p>{mergeOutcome}</p>
    {/if}
    {#if carriedLine}<p>{carriedLine}</p>{/if}

    {#if reanchored.length}
      <div class="group">
        <p>{reanchored.length === 1 ? "This note lost its exact anchor and now points to the whole block. Check where it belongs:" : "These notes lost their exact anchor and now point to the whole block. Check where they belong:"}</p>
        <ul>
          {#each reanchored as note (note.successor_note_id)}
            <li>
              <span>{knownOrder(note.block_order) ? `Block ${note.block_order}` : "Reader note"}{note.excerpt ? `: ${quoted(note.excerpt)}` : ""}</span>
              {#if note.block_id}
                <button type="button" class="link" on:click={() => onNavigate({ block_id: note.block_id, order: note.block_order })}>Show</button>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if leftBehindTotal}
      <div class="group">
        <p>{leftBehindTotal === 1 ? "This stays with the earlier structure and no longer appears here or in exports:" : "These stay with the earlier structure and no longer appear here or in exports:"}</p>
        <ul>
          {#each leftBehind as item (item.kind + item.predecessor_id)}
            <li><span>{leftBehindLabel(item)}{item.excerpt ? `: ${quoted(item.excerpt)}` : ""}</span></li>
          {/each}
        </ul>
        {#if leftBehindTotal > leftBehind.length}
          <p class="more">and {leftBehindTotal - leftBehind.length} more.</p>
        {/if}
      </div>
    {/if}
  </section>
{/if}

<style>
  .correction-result { display:grid; gap:.45rem; margin:0 0 1rem; padding:.75rem .9rem .85rem 1rem; border:1px solid var(--color-rule,#d0c8bc); border-left:3px solid color-mix(in srgb,var(--color-clay,#7c6053) 55%,var(--color-rule,#d0c8bc)); background:var(--color-surface,#faf8f3); color:var(--color-ink-soft,#4d4842); font-size:.8rem; line-height:1.5; }
  header { display:flex; align-items:flex-start; justify-content:space-between; gap:.75rem; }
  p { margin:0; }
  .title { color:var(--color-ink,#302d29); font-weight:650; }
  .dismiss { display:grid; place-items:center; flex:none; width:1.6rem; height:1.6rem; margin:-.2rem -.35rem 0 0; padding:0; border:0; background:transparent; color:var(--color-ink-muted,#675f56); cursor:pointer; }
  .dismiss:hover, .dismiss:focus-visible { background:var(--color-surface-muted,#e9e4db); color:var(--color-ink,#302d29); outline:0; }
  .dismiss:focus-visible { box-shadow:0 0 0 1px var(--color-rule-strong,#968b7d); }
  .dismiss svg { width:.85rem; height:.85rem; fill:none; stroke:currentColor; stroke-width:1.5; stroke-linecap:round; }
  .group { display:grid; gap:.25rem; padding-top:.35rem; border-top:1px solid color-mix(in srgb,var(--color-rule,#d0c8bc) 60%,transparent); }
  ul { display:grid; gap:.2rem; margin:0; padding:0; list-style:none; }
  li { display:flex; align-items:baseline; justify-content:space-between; gap:.75rem; }
  li span { min-width:0; overflow-wrap:anywhere; }
  .link { flex:none; padding:0; border:0; background:transparent; color:var(--color-clay,#7c6053); font:inherit; text-decoration:underline; text-decoration-color:color-mix(in srgb,currentColor 40%,transparent); text-underline-offset:.15em; cursor:pointer; }
  .link:hover, .link:focus-visible { color:var(--color-ink,#302d29); outline:0; }
  .more { color:var(--color-ink-muted,#675f56); }
</style>
