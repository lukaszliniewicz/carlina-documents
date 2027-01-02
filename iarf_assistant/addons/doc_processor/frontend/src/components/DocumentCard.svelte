<script lang="ts">
  import { CopyButton, Icon } from "@carlina/ui";
  import { createEventDispatcher } from "svelte";
  import type { ProcessedDocument } from "../lib/types";
  import { documentTitle, formatDate, formatStatusLabel, isFinished, languageName, statusTone } from "../lib/utils";
  import { getSourceFileUrl } from "../lib/api";
  import { documentAddress } from "../lib/address";
  import { agentRequest, agentStatus, lastActivity } from "../lib/agents";

  export let document: ProcessedDocument;
  export let index: number | null = null;
  export let canMoveUp = false;
  export let canMoveDown = false;
  export let removable = false;
  export let showDelete = true;
  export let note = "";

  type OverflowAction = "moveUp" | "moveDown" | "export" | "pdfPreview" | "reviewImages" | "resume" | "stop" | "details" | "remove" | "delete";

  const dispatch = createEventDispatcher<{
    crop: string;
    reviewImages: string;
    preview: string;
    issues: string;
    details: string;
    pdfPreview: string;
    export: string;
    delete: string;
    resume: string;
    pause: string;
    stop: string;
    moveUp: string;
    moveDown: string;
    remove: string;
  }>();

  $: isPdf = document.source_available && document.filename?.toLowerCase().endsWith(".pdf");
  $: downloadUrl = document.source_available ? getSourceFileUrl(document.id, "attachment") : "";

  // The text of a finished document does not need the file it came from.
  $: status = document.source_available === false && !isFinished(document.status) ? "missing_source" : document.status;
  $: readableByModel = status === "created" && document.agent?.state === "waiting";
  // While Carlina itself prepares a run, its own progress says more.
  $: agent = document.agent && document.agent.state !== "preparing" && status !== "missing_source" ? document.agent : null;
  $: tone = agent ? (agent.state === "waiting" ? "warning" : "info") : statusTone(status);
  $: progress = document.settings?.progress;
  $: progressValue = progress === undefined || progress === null ? null : Math.max(0, Math.min(100, Math.round(Number(progress) || 0)));
  $: progressMessage = document.settings?.progress_msg || "";
  $: canResume = status === "suspended" || Boolean(document.settings?.pdf_state);
  $: recoveryBlocked = status === "suspended" && document.settings?.mcp_recovery?.reason?.error_code === "recovery_replay_conflict";
  $: statusMessage =
    (recoveryBlocked ? "Saved responses no longer match the extraction request. Progress is preserved; recovery needs inspection." : "") ||
    (status === "suspended" ? "Extraction interrupted. Saved progress and accepted responses are preserved. Resume to continue." : "") ||
    document.error_message ||
    (status === "paused" ? "Extraction paused. Completed pages are saved." : "") ||
    (status === "cancelled" ? "Extraction stopped. Completed pages are saved." : "") ||
    (status === "missing_source" ? "Import the file again to read it." : "") ||
    (status === "error" ? "Extraction error." : "");
  $: isCompleted = isFinished(status);
  $: waitsItsTurn = status === "queued" || status === "scheduling";
  $: title = documentTitle(document);
  $: about = [
    document.metadata?.author,
    title === document.filename ? "" : document.filename,
    languageName(document.metadata?.language),
    formatDate(document.created_at)
  ].filter(Boolean);
  $: failedPages = document.settings?.metrics?.failed_pages?.length || 0;
  $: openIssues = isCompleted ? document.open_issues || 0 : 0;
  $: canRestore = Boolean(document.finished_version_kept) && !["processing", "pausing"].includes(status);
  $: overflowMenuId = `doc-actions-${document.id}`;

  let overflowOpen = false;
  let overflowContainer: HTMLDivElement;
  let overflowToggle: HTMLButtonElement;

  function closeOverflow(returnFocus = false) {
    overflowOpen = false;
    if (returnFocus) {
      overflowToggle?.focus();
    }
  }

  function open(event: MouseEvent) {
    // A new tab or window is the browser's business.
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    dispatch("preview", document.id);
  }

  function triggerOverflowAction(action: OverflowAction) {
    dispatch(action, document.id);
    closeOverflow();
  }

  function handleOverflowKeydown(event: KeyboardEvent) {
    if (overflowOpen && event.key === "Escape") {
      event.preventDefault();
      closeOverflow(true);
    }
  }

  function overflowKeyboard(node: HTMLElement) {
    node.addEventListener("keydown", handleOverflowKeydown);
    return {
      destroy() {
        node.removeEventListener("keydown", handleOverflowKeydown);
      },
    };
  }

  function handleOverflowFocusOut(event: FocusEvent) {
    const nextFocusedElement = event.relatedTarget;
    if (nextFocusedElement instanceof Node && overflowContainer?.contains(nextFocusedElement)) {
      return;
    }
    closeOverflow();
  }
</script>

<article class:menu-open={overflowOpen} class="dp-document-card {tone}">
  <div class="dp-document-main">
    <strong>{index !== null ? `${index + 1}. ` : ""}{#if isCompleted}<a href={documentAddress(document.id)} on:click={open}>{title}</a>{:else}{title}{/if}</strong>
    <p class="dp-document-about">{#each about as fact}<span>{fact}</span>{/each}</p>
    <div class="dp-document-meta">
      <span class="dp-status-badge {tone}">{agent ? agentStatus(agent) : formatStatusLabel(status)}</span>
      {#if agent}<span>{lastActivity(agent)}</span>{/if}
      {#if openIssues}
        <button class="dp-link" type="button" on:click={() => dispatch("issues", document.id)}>{openIssues} open {openIssues === 1 ? "issue" : "issues"}</button>
      {/if}
      {#if failedPages}<span class="dp-failed-pages">{failedPages} {failedPages === 1 ? "page" : "pages"} failed</span>{/if}
      {#if waitsItsTurn}<span>Starts by itself in the run of its collection</span>{/if}
      {#if note && !isCompleted}<span>{note}</span>{/if}
    </div>
  </div>

  <div class="dp-document-actions">
    {#if agent}
      {#if agent.state === "waiting"}
        <CopyButton label="Copy message for your agent" text={agentRequest(document)} />
      {/if}
    {:else if status === "preparing_crop_review"}
      <div class="dp-progress-note">
        <strong>{progressValue === null ? "Preparing pages" : `Preparing pages (${progressValue}%)`}</strong>
        {#if progressMessage}<small>{progressMessage}</small>{/if}
      </div>
    {:else if status === "needs_cropping"}
      <button class="button warning" type="button" on:click={() => dispatch("crop", document.id)}>
        <Icon name="crop" size={15} /> Set margins
      </button>
    {:else if status === "reviewing_images"}
      <button class="button info" type="button" on:click={() => dispatch("reviewImages", document.id)}>
        <Icon name="image" size={15} /> Review images
      </button>
    {:else if status === "processing" || status === "pausing"}
      <div class="dp-progress-note">
        <strong>{progressValue === null ? formatStatusLabel(status) : `${formatStatusLabel(status)} (${progressValue}%)`}</strong>
        {#if progressMessage}<small>{progressMessage}</small>{/if}
      </div>
      {#if document.settings?.engine_id === "llm_vision"}
        <button class="button" type="button" on:click={() => dispatch("pause", document.id)}><Icon name="pause" size={14} /> Pause</button>
      {/if}
    {:else if isCompleted}
      <button class="button" type="button" on:click={() => dispatch("preview", document.id)}>
        <Icon name="eye" size={15} /> Open
      </button>
    {:else if ["error", "paused", "cancelled", "missing_source", "suspended"].includes(status)}
      <div class="dp-error-note" title={statusMessage}>
        <span>{statusMessage}</span>
        {#if status !== "missing_source" && !recoveryBlocked}
          <button class="button" type="button" on:click={() => dispatch("resume", document.id)}>
            <Icon name="play" size={14} />
            {canResume ? "Resume" : "Retry"}
          </button>
        {/if}
      </div>
    {:else if !waitsItsTurn}
      <button class="button" type="button" on:click={() => dispatch("resume", document.id)}>
        <Icon name="play" size={14} /> Start
      </button>
    {/if}

    <div
      bind:this={overflowContainer}
      use:overflowKeyboard
      class="dp-document-overflow"
      role="group"
      aria-label={`Document actions for ${title}`}
      on:focusout={handleOverflowFocusOut}
    >
      <button
        bind:this={overflowToggle}
        class="dp-icon-btn dp-document-overflow-toggle"
        type="button"
        title="More document actions"
        aria-label={`More actions for ${title}`}
        aria-controls={overflowMenuId}
        aria-expanded={overflowOpen}
        on:click={() => (overflowOpen = !overflowOpen)}
      >
        <Icon name="more" size={18} />
      </button>
      <div
        id={overflowMenuId}
        class="dp-document-overflow-menu"
        role="group"
        aria-label={`More actions for ${title}`}
        hidden={!overflowOpen}
      >
        {#if canMoveUp || canMoveDown}
          <button class="button" type="button" disabled={!canMoveUp} on:click={() => triggerOverflowAction("moveUp")}>
            <Icon name="arrow-up" size={15} /> Move up
          </button>
          <button class="button" type="button" disabled={!canMoveDown} on:click={() => triggerOverflowAction("moveDown")}>
            <Icon name="arrow-down" size={15} /> Move down
          </button>
        {/if}

        {#if isCompleted}
          <button class="button" type="button" on:click={() => triggerOverflowAction("export")}>
            <Icon name="download" size={15} /> Export
          </button>
          {#if isPdf}
            <button class="button" type="button" on:click={() => triggerOverflowAction("reviewImages")}>
              <Icon name="crop" size={15} /> Adjust image crops
            </button>
            <button class="button" type="button" on:click={() => triggerOverflowAction("pdfPreview")}>
              <Icon name="file" size={15} /> Preview original PDF
            </button>
          {/if}
        {/if}

        {#if readableByModel}
          <button class="button" type="button" on:click={() => triggerOverflowAction("resume")}>
            <Icon name="brain" size={15} /> Read with a model instead
          </button>
        {/if}

        {#if canRestore}
          <button class="button" type="button" on:click={() => triggerOverflowAction("stop")}>
            <Icon name="refresh" size={15} /> Bring back finished version
          </button>
        {/if}

        {#if (status === "processing" || status === "pausing") && document.settings?.engine_id === "llm_vision"}
          <button class="button danger" type="button" on:click={() => triggerOverflowAction("stop")}>
            <Icon name="stop" size={14} /> Stop
          </button>
        {/if}

        <button class="button" type="button" on:click={() => triggerOverflowAction("details")}>
          <Icon name="logs" size={15} /> Processing details
        </button>

        {#if removable}
          <button class="button danger" type="button" on:click={() => triggerOverflowAction("remove")}><Icon name="close" size={14} /> Remove from collection</button>
        {/if}

        {#if document.source_available && !isPdf}
          <a class="button" href={downloadUrl} download={document.filename} on:click={() => closeOverflow()}>
            <Icon name="download" size={15} /> Download original
          </a>
        {/if}

        {#if showDelete}
          <button class="button danger" type="button" on:click={() => triggerOverflowAction("delete")}>
            <Icon name="trash" size={15} /> Delete document
          </button>
        {/if}
      </div>
    </div>
  </div>
</article>
