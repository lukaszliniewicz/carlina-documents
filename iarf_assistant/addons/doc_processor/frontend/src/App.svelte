<script lang="ts">
  import { Button, Dialog, Icon, PageHeader } from "@carlina/ui";
  import { onDestroy, onMount, tick } from "svelte";
  import {
    addProjectDocuments,
    controlDocument,
    controlProjectRun,
    createProject,
    deleteDocument,
    deleteProject,
    loadDocuments,
    loadEngines,
    loadModels,
    loadProjects,
    loadPromptEditor,
    processDocument,
    removeProjectDocument,
    reorderProjectDocuments,
    savePromptSettings,
    startProjectRun,
    updateProject,
    uploadDocument,
    uploadProjectDocuments
  } from "./lib/api";
  import { defaultProcessingSettings, normalizeProcessingSettings } from "./lib/options";
  import type {
    DocumentProject,
    EngineOption,
    ModelOption,
    Notice,
    ProcessedDocument,
    ProcessingSettings,
    PromptEditorSection,
    PromptSettings
  } from "./lib/types";
  import { documentsInRuns, documentTitle, formatStatusLabel, isActiveDocumentStatus, isActiveProjectStatus, isFinished, runStartedMessage, selectDefaultModels } from "./lib/utils";
  import { waitsForAgent } from "./lib/agents";
  import { documentAddress, libraryAddress, readAddress, type DocumentView, type LibraryAddress } from "./lib/address";
  import CropModal from "./components/CropModal.svelte";
  import DocumentPreviewModal from "./components/DocumentPreviewModal.svelte";
  import ExportModal from "./components/ExportModal.svelte";
  import ImageReviewModal from "./components/ImageReviewModal.svelte";
  import ImportDialog from "./components/ImportDialog.svelte";
  import LibraryView from "./components/LibraryView.svelte";
  import NewCollectionDialog from "./components/NewCollectionDialog.svelte";
  import NoticeBar from "./components/NoticeBar.svelte";
  import PdfPreviewModal from "./components/PdfPreviewModal.svelte";
  import ProcessingDetails from "./components/ProcessingDetails.svelte";
  import ProjectExportModal from "./components/ProjectExportModal.svelte";
  import ProjectView from "./components/ProjectView.svelte";
  import PromptStudioModal from "./components/PromptStudioModal.svelte";

  type Confirmation = {
    title: string;
    description: string;
    confirmLabel: string;
    action: () => Promise<void>;
  };

  export let currentPath = "";
  export let navigate: (href: string, options?: { replace?: boolean }) => unknown = (href, options) => {
    window.history[options?.replace ? "replaceState" : "pushState"]({}, "", href);
    void showPath(href);
  };

  let engines: EngineOption[] = [];
  let models: ModelOption[] = [];
  let settings: ProcessingSettings = defaultProcessingSettings();
  let promptSections: PromptEditorSection[] = [];
  let documents: ProcessedDocument[] = [];
  let projects: DocumentProject[] = [];
  let address: LibraryAddress = readAddress(currentPath);
  let loading = true;
  let loaded = false;
  let importing = false;
  let importOpen = false;
  let importFiles: File[] = [];
  let importCollection = "";
  let importProblem = "";
  let dropping = false;
  let promptSaving = false;
  let promptStudioOpen = false;
  let creatingProject = false;
  let collectionProblem = "";
  let newCollectionOpen = false;
  let notice: Notice | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let noticeTimer: ReturnType<typeof setTimeout> | null = null;
  let refreshBusy = false;
  let connectionError = "";
  let pollFailures = 0;
  let refreshGeneration = 0;
  let latestRefresh: Promise<void> = Promise.resolve();
  // The address names a document, and the library could not be read to look for it.
  let unresolved = false;
  let refreshAbortController: AbortController | null = null;
  let mounted = true;
  let confirmation: Confirmation | null = null;
  let confirmationBusy = false;

  let cropDocumentId: string | null = null;
  let imageReviewDocumentId: string | null = null;
  let previewDocumentId: string | null = null;
  let previewView: DocumentView = "text";
  let previewAnchor = "";
  let detailsDocumentId: string | null = null;
  let pdfPreviewDocument: { id: string; filename: string } | null = null;
  let exportDocumentId: string | null = null;
  let exportProjectId: string | null = null;

  $: activeProject = projects.find((project) => project.id === address.collection) || null;
  $: detailsDocument = documents.find((document) => document.id === detailsDocumentId) || null;

  onMount(() => {
    const handleVisibility = () => {
      if (document.hidden) {
        if (pollTimer) {
          clearTimeout(pollTimer);
          pollTimer = null;
        }
        return;
      }
      void refresh().catch((error) => console.warn("Document processor refresh failed.", error));
    };
    document.addEventListener("visibilitychange", handleVisibility);
    const handleOnline = () => { if (connectionError && !document.hidden) void refresh().catch(() => {}); };
    window.addEventListener("online", handleOnline);
    void initialize();
    return () => { document.removeEventListener("visibilitychange", handleVisibility); window.removeEventListener("online", handleOnline); };
  });

  onDestroy(() => {
    mounted = false;
    refreshAbortController?.abort();
    if (pollTimer) {
      clearTimeout(pollTimer);
    }
    if (noticeTimer) {
      clearTimeout(noticeTimer);
    }
  });

  async function initialize() {
    void prepareImport();
    try {
      await refresh();
    } catch {
      // The library says that it could not be loaded, and keeps trying.
    } finally {
      loading = false;
    }
    await follow(currentPath);
  }

  /** What the import dialog offers. Without it there is still a library to read. */
  async function prepareImport() {
    try {
      [models, engines] = await Promise.all([loadModels(), loadEngines()]);
    } catch (error) {
      console.warn("Document processor import options failed to load.", error);
    }
    const defaults = selectDefaultModels(models);
    settings = normalizeProcessingSettings({
      ...settings,
      parsing_model: settings.parsing_model || defaults.parsingModel,
      metadata_model: settings.metadata_model || defaults.metadataModel,
      // Without a model that sees images, an agent is the only reader there is.
      reader: models.some((model) => model.supports_vision) ? settings.reader : "agent"
    });
  }

  /** Read the library again. Whoever waits for a refresh that a newer one replaces gets the newer one. */
  function refresh(): Promise<void> {
    latestRefresh = readLibrary();
    return latestRefresh;
  }

  async function readLibrary(): Promise<void> {
    const generation = ++refreshGeneration;
    refreshAbortController?.abort();
    const controller = new AbortController();
    refreshAbortController = controller;
    try {
      const [nextDocuments, nextProjects] = await Promise.all([
        loadDocuments(controller.signal), loadProjects(controller.signal)
      ]);
      if (mounted && generation !== refreshGeneration) return latestRefresh;
      if (!mounted || controller.signal.aborted) return;
      documents = documentsInRuns(nextDocuments, nextProjects);
      projects = nextProjects;
      loaded = true;
      connectionError = "";
      pollFailures = 0;
      if (unresolved) {
        unresolved = false;
        openAddressed(address, (address.document || address.reviewed)!);
      }
    } catch (error) {
      if (mounted && generation !== refreshGeneration) return latestRefresh;
      if (mounted && !controller.signal.aborted) {
        connectionError = "Connection interrupted. Showing the last update and retrying automatically.";
        pollFailures = Math.min(pollFailures + 1, 4);
      }
      throw error;
    } finally {
      if (mounted && !controller.signal.aborted && generation === refreshGeneration) schedulePolling();
    }
  }

  function schedulePolling() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (document.hidden) {
      return;
    }
    const hasActiveDocuments = documents.some((document) => isActiveDocumentStatus(document.status) && !waitsForAgent(document));
    const hasActiveProjects = projects.some((project) => isActiveProjectStatus(project.latest_run?.status));
    // An agent can import or start something at any time, so a quiet library looks too.
    const quiet = !(hasActiveDocuments || hasActiveProjects || connectionError);
    pollTimer = setTimeout(async () => {
      try {
        await refresh();
      } catch (error) {
        console.warn("Document processor polling failed.", error);
      }
    }, quiet ? 20000 : Math.min(3000 * 2 ** pollFailures, 30000));
  }

  function showNotice(kind: Notice["kind"], message: string) {
    notice = { kind, message };
    if (noticeTimer) {
      clearTimeout(noticeTimer);
      noticeTimer = null;
    }
    if (kind !== "error") {
      noticeTimer = setTimeout(() => {
        if (notice?.message === message) {
          notice = null;
        }
        noticeTimer = null;
      }, 3500);
    }
  }

  function requestConfirmation(nextConfirmation: Confirmation) {
    confirmation = nextConfirmation;
  }

  async function confirmPendingAction() {
    if (!confirmation || confirmationBusy) return;
    confirmationBusy = true;
    const action = confirmation.action;
    try {
      await action();
      confirmation = null;
    } finally {
      confirmationBusy = false;
    }
  }

  async function refreshNow() {
    refreshBusy = true;
    try {
      await refresh();
    } catch {
      // The connection notice owns retry and disappears after recovery.
    } finally {
      refreshBusy = false;
    }
  }

  async function runAction(action: () => Promise<void>, fallback: string) {
    try {
      await action();
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return;
      }
      showNotice("error", error instanceof Error ? error.message : fallback);
    }
  }

  function openImport(files: File[] = []) {
    importFiles = files;
    importCollection = activeProject?.id || "";
    importProblem = "";
    importOpen = true;
  }

  async function handleImport() {
    importing = true;
    importProblem = "";
    const files = importFiles;
    // The dialog stays open, and what is changed there now is for the next import.
    const chosen = structuredClone(settings);
    const collection = projects.find((project) => project.id === importCollection);
    const forAgent = chosen.reader === "agent" && files.some((file) => file.name.toLowerCase().endsWith(".pdf"));
    const what = files.length === 1 ? files[0].name : `${files.length} documents`;
    try {
      if (collection) {
        await uploadProjectDocuments(collection.id, files, chosen);
      } else {
        // One after another, so that a file that is refused does not take the others with it.
        const failed: Array<{ file: File; reason: string }> = [];
        for (const file of files) {
          try {
            await uploadDocument(file, chosen);
          } catch (error) {
            failed.push({ file, reason: error instanceof Error ? error.message : "The import failed." });
          }
        }
        if (failed.length) {
          importFiles = failed.map(({ file }) => file);
          throw new Error(failed.map(({ file, reason }) => `${file.name}: ${reason}`).join(" "));
        }
      }
      importOpen = false;
      showNotice("success", forAgent
        ? `Imported ${what}. Copy the message beside a PDF and give it to your agent.`
        : collection ? `Added ${what} to “${collection.name}”.` : `Imported ${what}.`);
      if (collection && collection.id !== address.collection) navigate(libraryAddress(collection.id));
    } catch (error) {
      importProblem = error instanceof Error ? error.message : "The import failed.";
    } finally {
      importing = false;
      await refresh().catch(() => undefined);
    }
  }

  function carriesFiles(event: DragEvent): boolean {
    return Boolean(event.dataTransfer?.types.includes("Files"));
  }

  function handleDrop(event: DragEvent) {
    dropping = false;
    if (!carriesFiles(event)) return;
    // Otherwise the browser leaves the page and shows the file.
    event.preventDefault();
    if (!importOpen && !document.querySelector("dialog[open]")) openImport([...(event.dataTransfer?.files || [])]);
  }

  async function openPrompts() {
    await runAction(async () => {
      if (!promptSections.length) promptSections = (await loadPromptEditor()).sections;
      promptStudioOpen = true;
    }, "The prompts could not be loaded.");
  }

  async function handleSavePrompts(nextPrompts: PromptSettings) {
    promptSaving = true;
    await runAction(async () => {
      const payload = await savePromptSettings(nextPrompts);
      promptSections = payload.sections;
      showNotice("success", "Prompt settings saved.");
    }, "Failed to save prompt settings.");
    promptSaving = false;
  }

  function openNewCollection() {
    collectionProblem = "";
    newCollectionOpen = true;
  }

  async function handleCreateProject(name: string) {
    creatingProject = true;
    collectionProblem = "";
    try {
      const created = await createProject(name, 2);
      newCollectionOpen = false;
      await refresh().catch(() => undefined);
      navigate(libraryAddress(created.id));
    } catch (error) {
      collectionProblem = error instanceof Error ? error.message : "The collection could not be created.";
    } finally {
      creatingProject = false;
    }
  }

  function handleDeleteDocument(documentId: string) {
    const target = documents.find((document) => document.id === documentId);
    requestConfirmation({
      title: "Delete document?",
      description: `“${target ? documentTitle(target) : "This document"}” and its generated output will be removed. This cannot be undone.`,
      confirmLabel: "Delete document",
      action: () => runAction(async () => {
        await deleteDocument(documentId);
        showNotice("success", "Document deleted.");
        await refresh();
      }, "Failed to delete document.")
    });
  }

  async function handleResumeDocument(documentId: string) {
    await runAction(async () => {
      await processDocument(documentId);
      await refresh();
    }, "Failed to start document processing.");
  }

  async function handleControlDocument(documentId: string, action: "pause" | "stop") {
    if (action === "stop") {
      const replacing = documents.find((document) => document.id === documentId)?.finished_version_kept;
      requestConfirmation({
        title: replacing ? "Bring back the finished version?" : "Stop extraction?",
        description: replacing
          ? "The new extraction ends and its pages are discarded. The document returns as it was before, with your corrections."
          : "The worker will stop at the next safe boundary. Any recoverable partial output remains available for a later retry.",
        confirmLabel: replacing ? "Bring it back" : "Stop extraction",
        action: () => executeDocumentControl(documentId, action)
      });
      return;
    }
    await executeDocumentControl(documentId, action);
  }

  async function executeDocumentControl(documentId: string, action: "pause" | "stop") {
    await runAction(async () => {
      await controlDocument(documentId, action);
      await refresh();
    }, `Failed to ${action} document processing.`);
  }

  function handleDeleteProject(projectId: string) {
    const target = projects.find((project) => project.id === projectId);
    requestConfirmation({
      title: "Delete collection?",
      description: `“${target?.name || "This collection"}” will be removed. Its documents stay in the library.`,
      confirmLabel: "Delete collection",
      action: () => runAction(async () => {
        await deleteProject(projectId);
        navigate(libraryAddress());
        showNotice("success", "Collection deleted.");
        await refresh();
      }, "The collection could not be deleted.")
    });
  }

  async function handleUpdateConcurrency(projectId: string, value: number) {
    await runAction(async () => {
      await updateProject(projectId, { document_concurrency: Math.max(1, Math.min(10, value || 1)) });
      await refresh();
    }, "The number of documents at once could not be saved.");
  }

  async function handleAddProjectDocument(projectId: string, documentId: string) {
    await runAction(async () => {
      await addProjectDocuments(projectId, [documentId]);
      await refresh();
    }, "Failed to add document.");
  }

  async function handleRunProject(projectId: string) {
    await runAction(async () => {
      const run = await startProjectRun(projectId);
      showNotice("info", runStartedMessage(run.skipped_documents));
      await refresh();
    }, "The collection could not be processed.");
  }

  async function handleControlProjectRun(runId: string, action: "pause" | "resume" | "stop") {
    if (action === "stop") {
      requestConfirmation({
        title: "Stop processing the collection?",
        description: "Documents that wait will not be started. Documents in progress stop at the next safe point and keep the pages that are finished.",
        confirmLabel: "Stop",
        action: () => executeProjectRunControl(runId, action)
      });
      return;
    }
    await executeProjectRunControl(runId, action);
  }

  async function executeProjectRunControl(runId: string, action: "pause" | "resume" | "stop") {
    await runAction(async () => {
      await controlProjectRun(runId, action);
      await refresh();
    }, `The collection could not be ${{ pause: "paused", resume: "resumed", stop: "stopped" }[action]}.`);
  }

  async function handleMoveProjectDocument(project: DocumentProject, documentId: string, offset: number) {
    const ids = project.documents.map((entry) => entry.document_id);
    const index = ids.indexOf(documentId);
    const target = index + offset;
    if (index < 0 || target < 0 || target >= ids.length) {
      return;
    }
    [ids[index], ids[target]] = [ids[target], ids[index]];
    await runAction(async () => {
      await reorderProjectDocuments(project.id, ids);
      await refresh();
    }, "The order could not be saved.");
  }

  async function handleRemoveProjectDocument(projectId: string, documentId: string) {
    await runAction(async () => {
      await removeProjectDocument(projectId, documentId);
      await refresh();
    }, "The document could not be removed from the collection.");
  }

  /** Show what an address names, such as a document or a review that an agent gave a link to. */
  async function follow(path: string) {
    const next = readAddress(path);
    address = next;
    unresolved = false;
    if (next.document && next.document === previewDocumentId) {
      previewView = next.view;
      return;
    }
    previewDocumentId = null;
    closeReviewModals();
    const id = next.document || next.reviewed;
    if (!id) return;
    if (next.reviewed || !documents.some((document) => document.id === id)) {
      const current = await refresh().then(() => true, () => false);
      if (address !== next) return;
      if (!current) {
        unresolved = true;
        return;
      }
    }
    openAddressed(next, id);
  }

  function openAddressed(next: LibraryAddress, id: string) {
    const linked = documents.find((document) => document.id === id);
    if (next.review === "crop" && linked?.status === "needs_cropping") cropDocumentId = id;
    else if (next.review === "images" && linked?.status === "reviewing_images") imageReviewDocumentId = id;
    else if (linked && isFinished(linked.status)) {
      previewView = next.view;
      previewDocumentId = id;
    } else {
      showNotice("info", linked
        ? `“${documentTitle(linked)}” cannot be opened yet: ${formatStatusLabel(linked.status).toLowerCase()}.`
        : "That document is not in your library.");
      navigate(libraryAddress(next.collection), { replace: true });
    }
  }

  export async function showPath(path: string) {
    // The library may still be loading, and follows this address when it has.
    currentPath = path;
    await follow(path);
  }

  function openDocument(id: string, view: DocumentView = "text") {
    previewAnchor = "";
    navigate(documentAddress(id, { view, collection: address.collection }));
  }

  async function closeDocument() {
    previewDocumentId = null;
    previewAnchor = "";
    // The dialog has asked about unsaved changes; the address must not ask again.
    await tick();
    navigate(libraryAddress(address.collection));
  }

  function showPdf(id: string) {
    const source = documents.find((document) => document.id === id);
    pdfPreviewDocument = { id, filename: source?.filename || "" };
  }

  function closeReviewModals() {
    cropDocumentId = null;
    imageReviewDocumentId = null;
  }
</script>

<svelte:window
  on:dragover={(event) => { if (carriesFiles(event)) { event.preventDefault(); dropping = !document.querySelector("dialog[open]"); } }}
  on:dragleave={(event) => { if (!event.relatedTarget) dropping = false; }}
  on:drop={handleDrop}
/>

<main class="dp-shell" class:dropping>
  <div class="dp-workspace">
    <PageHeader
      title={activeProject?.name || "Library"}
      description={activeProject ? `Collection, ${formatStatusLabel(activeProject.latest_run?.status || "created").toLowerCase()}` : ""}
    >
      {#snippet actions()}
        {#if activeProject}
          <Button variant="quiet" size="sm" onclick={() => navigate(libraryAddress())}><Icon name="arrow-left" size={15} /> Library</Button>
        {:else}
          <Button variant="quiet" size="sm" disabled={promptSaving} onclick={openPrompts}>Prompts</Button>
          <Button variant="quiet" size="sm" onclick={openNewCollection}>New collection</Button>
        {/if}
        <Button size="sm" onclick={() => openImport()}><Icon name="upload" size={15} /> Import</Button>
      {/snippet}
    </PageHeader>

    <NoticeBar {notice} />
    {#if connectionError && loaded}<div class="dp-notice warning" role="status">{connectionError} <button type="button" class="button compact" disabled={refreshBusy} on:click={refreshNow}>Retry now</button></div>{/if}
    {#if activeProject}
      <ProjectView
        project={activeProject}
        {documents}
        on:import={() => openImport()}
        on:deleteProject={(event) => handleDeleteProject(event.detail)}
        on:exportProject={(event) => (exportProjectId = event.detail)}
        on:updateConcurrency={(event) => handleUpdateConcurrency(activeProject.id, event.detail)}
        on:addDocument={(event) => handleAddProjectDocument(activeProject.id, event.detail)}
        on:runProject={(event) => handleRunProject(event.detail)}
        on:controlRun={(event) => handleControlProjectRun(event.detail.runId, event.detail.action)}
        on:removeDocument={(event) => handleRemoveProjectDocument(activeProject.id, event.detail)}
        on:moveDocument={(event) => handleMoveProjectDocument(activeProject, event.detail.documentId, event.detail.offset)}
        on:crop={(event) => (cropDocumentId = event.detail)}
        on:reviewImages={(event) => (imageReviewDocumentId = event.detail)}
        on:preview={(event) => openDocument(event.detail)}
        on:issues={(event) => openDocument(event.detail, "issues")}
        on:details={(event) => (detailsDocumentId = event.detail)}
        on:pdfPreview={(event) => showPdf(event.detail)}
        on:export={(event) => (exportDocumentId = event.detail)}
        on:delete={(event) => handleDeleteDocument(event.detail)}
        on:resume={(event) => handleResumeDocument(event.detail)}
        on:pause={(event) => handleControlDocument(event.detail, "pause")}
        on:stop={(event) => handleControlDocument(event.detail, "stop")}
      />
    {:else}
      <LibraryView
        {documents}
        collections={projects}
        {loading}
        unreadable={!loaded}
        on:import={() => openImport()}
        on:retry={refreshNow}
        on:collection={(event) => navigate(libraryAddress(event.detail || null))}
        on:crop={(event) => (cropDocumentId = event.detail)}
        on:reviewImages={(event) => (imageReviewDocumentId = event.detail)}
        on:preview={(event) => openDocument(event.detail)}
        on:issues={(event) => openDocument(event.detail, "issues")}
        on:details={(event) => (detailsDocumentId = event.detail)}
        on:pdfPreview={(event) => showPdf(event.detail)}
        on:export={(event) => (exportDocumentId = event.detail)}
        on:delete={(event) => handleDeleteDocument(event.detail)}
        on:resume={(event) => handleResumeDocument(event.detail)}
        on:pause={(event) => handleControlDocument(event.detail, "pause")}
        on:stop={(event) => handleControlDocument(event.detail, "stop")}
      />
    {/if}
  </div>
</main>

{#if importOpen}
  <ImportDialog
    bind:settings
    bind:files={importFiles}
    bind:collection={importCollection}
    bind:problem={importProblem}
    {engines}
    {models}
    collections={projects}
    busy={importing}
    onclose={() => (importOpen = false)}
    on:upload={handleImport}
  />
{/if}

{#if newCollectionOpen}
  <NewCollectionDialog busy={creatingProject} problem={collectionProblem} oncreate={handleCreateProject} onclose={() => (newCollectionOpen = false)} />
{/if}

{#if detailsDocument}
  <ProcessingDetails document={detailsDocument} onclose={() => (detailsDocumentId = null)} />
{/if}

<PromptStudioModal
  open={promptStudioOpen}
  sections={promptSections}
  {settings}
  saving={promptSaving}
  on:close={() => (promptStudioOpen = false)}
  on:save={(event) => handleSavePrompts(event.detail)}
/>

<CropModal
  open={Boolean(cropDocumentId)}
  documentId={cropDocumentId}
  on:close={closeReviewModals}
  on:saved={async () => {
    closeReviewModals();
    await refresh();
  }}
/>

<ImageReviewModal
  open={Boolean(imageReviewDocumentId)}
  documentId={imageReviewDocumentId}
  completed={["completed", "completed_with_errors"].includes(documents.find((item) => item.id === imageReviewDocumentId)?.status || "")}
  on:close={closeReviewModals}
  on:saved={async () => {
    closeReviewModals();
    await refresh();
  }}
/>

<DocumentPreviewModal
  open={Boolean(previewDocumentId)}
  documentId={previewDocumentId}
  initialAnchor={previewAnchor}
  initialView={previewView}
  on:close={closeDocument}
  on:view={(event) => previewDocumentId && navigate(documentAddress(previewDocumentId, { view: event.detail, collection: address.collection }), { replace: true })}
  on:export={(event) => (exportDocumentId = event.detail)}
  on:saved={refresh}
/>

<ExportModal open={Boolean(exportDocumentId)} documentId={exportDocumentId} document={documents.find((item) => item.id === exportDocumentId) || null} on:close={() => (exportDocumentId = null)} on:inspect={(event) => { exportDocumentId = null; openDocument(event.detail.documentId); previewAnchor = event.detail.anchor; }} />
<ProjectExportModal open={Boolean(exportProjectId)} projectId={exportProjectId} projectName={projects.find((item) => item.id === exportProjectId)?.name || ""} on:close={() => (exportProjectId = null)} />
<PdfPreviewModal
  open={Boolean(pdfPreviewDocument)}
  documentId={pdfPreviewDocument?.id ?? null}
  filename={pdfPreviewDocument?.filename ?? ""}
  on:close={() => (pdfPreviewDocument = null)}
/>

{#if confirmation}
  {@const pendingConfirmation = confirmation}
  <Dialog
    open={true}
    title={pendingConfirmation.title}
    description="Please review this irreversible action."
    size="sm"
    onclose={() => {
      if (!confirmationBusy) confirmation = null;
    }}
  >
    <p class="dp-confirmation-copy">{pendingConfirmation.description}</p>
    {#snippet footer()}
      <Button variant="quiet" disabled={confirmationBusy} onclick={() => (confirmation = null)}>
        Cancel
      </Button>
      <Button variant="danger" disabled={confirmationBusy} onclick={confirmPendingAction}>
        {confirmationBusy ? "Working…" : pendingConfirmation.confirmLabel}
      </Button>
    {/snippet}
  </Dialog>
{/if}
