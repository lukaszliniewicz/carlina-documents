<script lang="ts">
  import { Button, EmptyState, Icon } from "@carlina/ui";
  import { createEventDispatcher } from "svelte";
  import type { DocumentProject, ProcessedDocument, ProjectRunDocument } from "../lib/types";
  import { documentInRun, documentTitle, projectHasCompletedDocument, skippedNote } from "../lib/utils";
  import DocumentCard from "./DocumentCard.svelte";

  export let project: DocumentProject;
  export let documents: ProcessedDocument[] = [];
  const dispatch = createEventDispatcher<{
    import: void;
    deleteProject: string;
    exportProject: string;
    updateConcurrency: number;
    addDocument: string;
    runProject: string;
    controlRun: { runId: string; action: "pause" | "resume" | "stop" };
    removeDocument: string;
    moveDocument: { documentId: string; offset: number };
  }>();

  let selectedDocumentId = "";

  $: run = project.latest_run;
  $: runStatus = run?.status || "created";
  $: runDocuments = new Map<string, ProjectRunDocument>((run?.documents || []).map((entry) => [entry.document_id, entry]));
  $: existingIds = new Set(project.documents.map((entry) => entry.document_id));
  $: availableDocuments = documents.filter((document) => !existingIds.has(document.id) && document.source_available !== false);
  // The list knows more about a document than the collection does, such as its open issues.
  $: known = new Map(documents.map((document) => [document.id, document]));
  $: hasCompleted = projectHasCompletedDocument(project);
  $: activeRun = run && !["completed", "completed_with_errors", "cancelled"].includes(runStatus);

  function addSelectedDocument() {
    if (selectedDocumentId) {
      dispatch("addDocument", selectedDocumentId);
      selectedDocumentId = "";
    }
  }
</script>

<section class="dp-content-panel">
  <div class="dp-project-toolbar">
    {#if !run || ["completed", "completed_with_errors", "cancelled"].includes(runStatus)}
      <Button disabled={!project.document_count} onclick={() => dispatch("runProject", project.id)}>
        <Icon name="play" size={15} /> Process all
      </Button>
    {:else if runStatus === "paused"}
      <Button onclick={() => dispatch("controlRun", { runId: run.id, action: "resume" })}>
        <Icon name="play" size={15} /> Resume
      </Button>
      <Button variant="outline" onclick={() => dispatch("controlRun", { runId: run.id, action: "stop" })}>
        <Icon name="stop" size={15} /> Stop
      </Button>
    {:else}
      <Button variant="outline" onclick={() => dispatch("controlRun", { runId: run.id, action: "pause" })}>
        <Icon name="pause" size={15} /> Pause
      </Button>
      <Button variant="outline" onclick={() => dispatch("controlRun", { runId: run.id, action: "stop" })}>
        <Icon name="stop" size={15} /> Stop
      </Button>
    {/if}

    <label class="dp-inline-field">
      <span>Documents at once</span>
      <input
        type="number"
        min="1"
        max="10"
        value={Number(project.settings?.document_concurrency || 2)}
        on:change={(event) => dispatch("updateConcurrency", Number(event.currentTarget.value) || 1)}
      />
    </label>

    {#if availableDocuments.length}
      <select aria-label="Document from the library" bind:value={selectedDocumentId}>
        <option value="">Add from the library…</option>
        {#each availableDocuments as document (document.id)}
          <option value={document.id}>{documentTitle(document)}</option>
        {/each}
      </select>
      <Button variant="outline" disabled={!selectedDocumentId} onclick={addSelectedDocument}>Add</Button>
    {/if}

    <span class="dp-toolbar-spacer"></span>

    <Button variant="quiet" disabled={!hasCompleted} onclick={() => dispatch("exportProject", project.id)}>
      <Icon name="download" size={15} /> Export all
    </Button>
    <Button variant="quiet" onclick={() => dispatch("deleteProject", project.id)}>
      <Icon name="trash" size={15} /> Delete collection
    </Button>
  </div>

  {#if run && activeRun}
    <div class="dp-run-progress" role="progressbar" aria-label="Documents processed" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(Number(run.progress || 0))}>
      <span style={`width:${Number(run.progress || 0)}%`}></span>
    </div>
  {/if}

  <div class="dp-document-list">
    {#if project.documents.length}
      {#each project.documents as entry, index (entry.document_id)}
        {#if entry.document}
          {@const runEntry = runDocuments.get(entry.document_id)}
          <DocumentCard
            document={documentInRun(known.get(entry.document_id) || entry.document, runEntry, Boolean(activeRun))}
            note={skippedNote(runEntry)}
            {index}
            showDelete={false}
            removable={true}
            canMoveUp={index > 0}
            canMoveDown={index < project.documents.length - 1}
            on:moveUp={(event) => dispatch("moveDocument", { documentId: event.detail, offset: -1 })}
            on:moveDown={(event) => dispatch("moveDocument", { documentId: event.detail, offset: 1 })}
            on:remove={(event) => dispatch("removeDocument", event.detail)}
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
        {/if}
      {/each}
    {:else}
      <EmptyState
        icon="folder"
        title="This collection is empty"
        description="Import files into it, or add documents that are already in your library."
      >
        {#snippet actions()}<Button onclick={() => dispatch("import")}>Import documents</Button>{/snippet}
      </EmptyState>
    {/if}
  </div>
</section>
