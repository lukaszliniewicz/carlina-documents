<script lang="ts">
  import { Dialog } from "@carlina/ui";
  import type { ProcessedDocument } from "../lib/types";
  import { documentTitle, formatDateTime, formatDuration, formatModelsUsed, readByAgent } from "../lib/utils";

  export let document: ProcessedDocument;
  export let onclose: () => void;

  const count = (value: unknown) => Number(value || 0);

  $: metrics = document.settings?.metrics;
  $: tokens = [
    { value: count(metrics?.prompt_tokens), name: "read" },
    { value: count(metrics?.completion_tokens), name: "written" },
    { value: count(metrics?.cached_prompt_tokens), name: "from the cache" }
  ].filter(({ value }) => value > 0).map(({ value, name }) => `${value.toLocaleString()} ${name}`).join(", ");
  $: rows = [
    { name: "File", value: document.filename },
    { name: "Imported", value: formatDateTime(document.created_at) },
    { name: "Last changed", value: document.updated_at ? formatDateTime(document.updated_at) : "" },
    { name: "Read by", value: readByAgent(document.settings) ? "An AI agent" : formatModelsUsed(document.settings) },
    { name: "Time taken", value: formatDuration(metrics?.duration_seconds) },
    { name: "Cost", value: count(metrics?.cost) > 0 ? `$${count(metrics?.cost).toFixed(4)}` : "" },
    { name: "Tokens", value: tokens },
    { name: "Page joins checked by a model", value: count(metrics?.boundary_llm_reviews) || "" },
    { name: "Pages that failed", value: metrics?.failed_pages?.length || "" }
  ].filter(({ value }) => value);
</script>

<Dialog open title="Processing details" description={documentTitle(document)} {onclose}>
  <dl class="dp-details">
    {#each rows as { name, value } (name)}
      <div><dt>{name}</dt><dd>{value}</dd></div>
    {/each}
  </dl>
</Dialog>
