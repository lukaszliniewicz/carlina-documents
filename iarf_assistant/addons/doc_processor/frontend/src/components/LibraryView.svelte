<script lang="ts">
  import { Button, CountFilter, EmptyState, Icon, SearchField } from "@carlina/ui";
  import { createEventDispatcher } from "svelte";
  import type { DocumentProject, ProcessedDocument } from "../lib/types";
  import { isActiveDocumentStatus, isFinished, needsDocumentAttention, sortDocuments, type LibraryOrder } from "../lib/utils";
  import { waitsForAgent } from "../lib/agents";
  import DocumentCard from "./DocumentCard.svelte";

  export let documents: ProcessedDocument[] = [];
  export let collections: DocumentProject[] = [];
  export let loading = false;
  /** The library has not been read yet, so nothing can be said about it. */
  export let unreadable = false;

  const dispatch = createEventDispatcher<{
    import: void;
    retry: void;
    collection: string;
  }>();

  let query = "";
  let statusFilter = "all";
  let order: LibraryOrder = "newest";

  function matchesStatus(document: ProcessedDocument, filter: string): boolean {
    if (filter === "agent") return waitsForAgent(document);
    if (filter === "active") return (isActiveDocumentStatus(document.status) || document.status === "queued") && !waitsForAgent(document);
    if (filter === "ready") return isFinished(document.status);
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
  $: filteredDocuments = sortDocuments(documents.filter((document) => {
    const metadata = document.metadata;
    const searchable = [
      document.filename,
      metadata?.title,
      metadata?.author
    ].filter(Boolean).join(" ").toLocaleLowerCase();
    return matchesStatus(document, statusFilter) && (!normalizedQuery || searchable.includes(normalizedQuery));
  }), order);

  function showEverything() {
    query = "";
    statusFilter = "all";
  }
</script>

<section class="dp-content-panel">
  {#if documents.length || collections.length}
    <div class="dp-library-tools">
      <CountFilter
        label="Show documents by status"
        options={statusOptions}
        value={statusFilter}
        onchange={(value) => (statusFilter = value)}
      />
      <div class="dp-library-choices">
        <SearchField
          id="doc-processor-library-search"
          value={query}
          label="Search documents"
          placeholder="Search title, author or file name"
          oninput={(value) => (query = value)}
        />
        {#if collections.length}
          <select aria-label="Collection" value="" on:change={(event) => dispatch("collection", event.currentTarget.value)}>
            <option value="">All collections</option>
            {#each collections as collection (collection.id)}
              <option value={collection.id}>{collection.name} ({collection.document_count})</option>
            {/each}
          </select>
        {/if}
        <select aria-label="Order" bind:value={order}>
          <option value="newest">Newest first</option>
          <option value="changed">Last changed first</option>
          <option value="title">By title</option>
        </select>
      </div>
    </div>
  {/if}

  {#if loading}
    <div class="dp-loading-state">
      <Icon name="refresh" size={20} class="dp-spin" />
      <span>Loading your documents…</span>
    </div>
  {:else if unreadable}
    <EmptyState
      icon="warning"
      title="Your library could not be loaded"
      description="This says nothing about your documents, only that the list did not arrive. Carlina keeps trying."
    >
      {#snippet actions()}<Button onclick={() => dispatch("retry")}>Try again</Button>{/snippet}
    </EmptyState>
  {:else if !documents.length}
    <EmptyState
      icon="file"
      title="No documents yet"
      description="Import a PDF, an EPUB, a Word file or a web page. You can also drop files anywhere on this page, or ask your AI agent to import them."
    >
      {#snippet actions()}<Button onclick={() => dispatch("import")}>Import documents</Button>{/snippet}
    </EmptyState>
  {:else if !filteredDocuments.length}
    <EmptyState
      icon="search"
      title="No matching documents"
      description="No document has this status and contains these words in its title, author or file name."
    >
      {#snippet actions()}<Button variant="outline" onclick={showEverything}>Show all documents</Button>{/snippet}
    </EmptyState>
  {:else}
    <div class="dp-document-list">
      {#each filteredDocuments as document (document.id)}
        <DocumentCard
          {document}
          on:crop
          on:reviewImages
          on:preview
          on:issues
          on:details
          on:pdfPreview
          on:export
          on:delete
          on:resume
          on:pause
          on:stop
        />
      {/each}
    </div>
  {/if}
</section>
