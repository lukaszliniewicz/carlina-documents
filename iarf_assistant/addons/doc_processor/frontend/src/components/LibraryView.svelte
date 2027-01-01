<script lang="ts">
  import { CountFilter, EmptyState, Icon, SearchField } from "@carlina/ui";
  import { createEventDispatcher } from "svelte";
  import type { ProcessedDocument } from "../lib/types";
  import { isActiveDocumentStatus, needsDocumentAttention } from "../lib/utils";
  import { waitsForAgent } from "../lib/agents";
  import DocumentCard from "./DocumentCard.svelte";

  export let documents: ProcessedDocument[] = [];
  export let loading = false;

  const dispatch = createEventDispatcher<{
    crop: string;
    reviewImages: string;
    preview: string;
    pdfPreview: string;
    export: string;
    delete: string;
    resume: string;
    pause: string;
    stop: string;
  }>();

  let query = "";
  let statusFilter = "all";

  function matchesStatus(document: ProcessedDocument, filter: string): boolean {
    if (filter === "agent") return waitsForAgent(document);
    if (filter === "active") return isActiveDocumentStatus(document.status) && !waitsForAgent(document);
    if (filter === "ready") return ["completed", "completed_with_errors"].includes(document.status);
    if (filter === "review") return needsDocumentAttention(document.status);
    return true;
  }

  $: statusOptions = [
    { value: "all", label: "All" },
    { value: "agent", label: "Waiting for an agent" },
    { value: "active", label: "Processing" },
    { value: "ready", label: "Ready" },
    { value: "review", label: "Needs attention" }
  ].map((option) => ({
    ...option,
    count: documents.filter((document) => matchesStatus(document, option.value)).length
  }));
  $: normalizedQuery = query.trim().toLocaleLowerCase();
  $: filteredDocuments = documents.filter((document) => {
    const metadata = document.metadata;
    const searchable = [
      document.filename,
      metadata?.title,
      metadata?.author,
      document.status
    ].filter(Boolean).join(" ").toLocaleLowerCase();
    return matchesStatus(document, statusFilter) && (!normalizedQuery || searchable.includes(normalizedQuery));
  });
</script>

<section class="dp-content-panel">
  <div class="dp-library-tools">
    <CountFilter
      label="Show documents by status"
      options={statusOptions}
      value={statusFilter}
      onchange={(value) => (statusFilter = value)}
    />
    <SearchField
      id="doc-processor-library-search"
      value={query}
      label="Search documents"
      placeholder="Search filename, title, author, or status"
      oninput={(value) => (query = value)}
    />
  </div>

  {#if loading}
    <div class="dp-loading-state">
      <Icon name="refresh" size={20} class="dp-spin" />
      <span>Loading document library…</span>
    </div>
  {:else if !documents.length}
    <EmptyState
      icon="file"
      title="No documents yet"
      description="Upload a source document from the processing panel to begin extraction."
    />
  {:else if !filteredDocuments.length}
    <EmptyState
      icon="search"
      title="No matching documents"
      description="Change the search term or status filter to widen the library view."
    />
  {:else}
    <div class="dp-document-list">
      {#each filteredDocuments as document (document.id)}
        <DocumentCard
          {document}
          on:crop={(event) => dispatch("crop", event.detail)}
          on:reviewImages={(event) => dispatch("reviewImages", event.detail)}
          on:preview={(event) => dispatch("preview", event.detail)}
          on:pdfPreview={(event) => dispatch("pdfPreview", event.detail)}
          on:export={(event) => dispatch("export", event.detail)}
          on:delete={(event) => dispatch("delete", event.detail)}
          on:resume={(event) => dispatch("resume", event.detail)}
          on:pause={(event) => dispatch("pause", event.detail)}
          on:stop={(event) => dispatch("stop", event.detail)}
        />
      {/each}
    </div>
  {/if}
</section>
