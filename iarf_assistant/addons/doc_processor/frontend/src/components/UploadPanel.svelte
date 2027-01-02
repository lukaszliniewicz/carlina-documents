<script lang="ts">
  import { Icon } from "@carlina/ui";
  import { createEventDispatcher, onMount } from "svelte";
  import {
    loadReasoningSettings as fetchReasoningSettings,
    saveReasoningSettings
  } from "../lib/api";
  import {
    ACCEPTED_DOCUMENT_TYPES,
    applyBookQualityProfile,
    normalizeProcessingSettings
  } from "../lib/options";
  import type {
    DocumentProject,
    EngineOption,
    ModelOption,
    ProcessingSettings,
    ReasoningSlots
  } from "../lib/types";
  import { refusedFiles } from "../lib/options";

  export let engines: EngineOption[] = [];
  export let models: ModelOption[] = [];
  export let settings: ProcessingSettings;
  export let busy = false;
  export let collections: DocumentProject[] = [];
  /** The collection that the files go to, or an empty string. */
  export let collection = "";
  export let files: File[] = [];
  /** Why the last import did not work, or what has to be chosen first. */
  export let problem = "";
  let reasoningProblem = "";
  /** Files that were chosen here and cannot be imported. */
  let refusedNames: string[] = [];

  const dispatch = createEventDispatcher<{ upload: void }>();
  let fileInput: HTMLInputElement | undefined;
  let dragOver = false;
  let reasoningSlots: ReasoningSlots = {};
  // Keep these as reactive values instead of hiding what they depend on behind
  // a function call. Svelte's legacy reactive compiler can otherwise miss a
  // change and leave the wrong options on the screen.
  $: hasSelectedPdf = files.some((file) => file.name.toLowerCase().endsWith(".pdf"));
  $: forAgent = hasSelectedPdf && settings.reader === "agent";
  $: engine = settings.processing_profile === "book_quality" ? "llm_vision" : settings.engine;
  // Custom auto is resolved by the backend and may select a non-vision
  // engine. Book quality and explicit LLM Vision deliberately require it.
  $: parsingNeedsVision = hasSelectedPdf && engine === "llm_vision";
  $: metadataNeedsVision = parsingNeedsVision && settings.metadata_prepass;

  const bookQualityEnforcedFields = new Set<keyof ProcessingSettings>([
    "engine",
    "removehf",
    "ignore_footnotes",
    "simple_footnotes",
    "prompt_cache",
    "metadata_prepass",
    "metadata_pages",
    "metadata_end_pages",
    "metadata_delete_flagged_pages",
    "toc_handling",
    "append_previous",
    "extract_images",
    "correct_images",
    "parallel_pages",
    "skip_cropping"
  ]);

  $: modelsByProvider = models.reduce<Record<string, ModelOption[]>>((acc, model) => {
    const provider = model.provider || "Other";
    if (!acc[provider]) acc[provider] = [];
    acc[provider].push(model);
    return acc;
  }, {});

  function set<K extends keyof ProcessingSettings>(key: K, value: ProcessingSettings[K]) {
    // A profile is an explicit, reproducible set of request fields.  Editing
    // any one of those fields deliberately makes the request Custom instead
    // of silently claiming that Book quality is still in force.
    const processing_profile =
      key === "processing_profile" || settings.processing_profile !== "book_quality" || !bookQualityEnforcedFields.has(key)
        ? settings.processing_profile
        : "custom";
    settings = normalizeProcessingSettings({ ...settings, processing_profile, [key]: value });
  }

  function setProfile(profile: ProcessingSettings["processing_profile"]) {
    settings = profile === "book_quality"
      ? applyBookQualityProfile(settings)
      : normalizeProcessingSettings({ ...settings, processing_profile: "custom" });
  }

  function reasoningLevels(modelId: string): string[] {
    const model = models.find((candidate) => candidate.id === modelId);
    if (!model?.supports_reasoning) return [];
    return model.supported_reasoning_levels?.length ? model.supported_reasoning_levels : [];
  }

  function reasoningValue(slot: string, modelId: string): string {
    const config = reasoningSlots[slot];
    const levels = reasoningLevels(modelId);
    return config?.model_id === modelId && levels.includes(config.level) ? config.level : "default";
  }

  async function loadReasoningSettings() {
    try {
      reasoningSlots = await fetchReasoningSettings();
    } catch (error) {
      console.warn("Unable to load Document Processor reasoning settings.", error);
    }
  }

  async function saveReasoningSetting(slot: string, modelId: string, level: string) {
    const previousSlots = reasoningSlots;
    reasoningSlots = { ...reasoningSlots, [slot]: { model_id: modelId, level } };
    try {
      reasoningSlots = await saveReasoningSettings({
        [slot]: { model_id: modelId, level }
      });
      reasoningProblem = "";
    } catch (error) {
      reasoningSlots = previousSlots;
      reasoningProblem = error instanceof Error ? error.message : "Unable to save reasoning settings.";
    }
  }

  onMount(() => {
    void loadReasoningSettings();
  });

  function addFiles(chosen: Iterable<File> | null | undefined) {
    if (busy || !chosen) return;
    const added = [...chosen];
    const refused = new Set(refusedFiles(added));
    const known = new Set(files.map((file) => `${file.name}:${file.size}:${file.lastModified}`));
    files = [
      ...files,
      ...added.filter((file) => !refused.has(file) && !known.has(`${file.name}:${file.size}:${file.lastModified}`))
    ];
    refusedNames = [...new Set([...refusedNames, ...[...refused].map((file) => file.name)])];
    problem = refusal();
    if (fileInput) fileInput.value = "";
  }

  function removeFile(file: File) {
    files = files.filter((item) => item !== file);
    // What was wrong may have been about that file.
    problem = refusal();
  }

  function refusal(): string {
    return refusedNames.length
      ? `${refusedNames.join(", ")} cannot be imported. Choose PDF, EPUB, DOCX, ODT, RTF, HTML, FB2, CSV, MSG or TXT files.`
      : "";
  }

  function modelIsVisionReady(modelId: string): boolean {
    return Boolean(models.find((model) => model.id === modelId)?.supports_vision);
  }

  $: profileSummary = settings.processing_profile === "book_quality"
    ? "Reads page after page with a model that sees images. Finds title and contents first, keeps footnotes, leaves out running headers, and lets you check margins and pictures. Slower and more expensive than the other engines."
    : "The options below are used exactly as they are set.";

  function submit() {
    if (!files.length || busy) return;
    problem = forAgent ? "" : missingModel();
    if (!problem) dispatch("upload");
  }

  function missingModel(): string {
    if (!models.length && parsingNeedsVision) {
      return "No usable models are available. Configure a provider and a vision-capable model in Settings → Models, or let your AI agent read the pages.";
    }
    if (parsingNeedsVision && !modelIsVisionReady(settings.parsing_model)) {
      return "The selected extraction model is not known to read images. Choose one that does, or mark it as a vision model in Settings → Models.";
    }
    if (metadataNeedsVision && !modelIsVisionReady(settings.metadata_model)) {
      return "The selected metadata model is not known to read images. Choose one that does, or mark it as a vision model in Settings → Models.";
    }
    return "";
  }
</script>

<form class="dp-upload-form" autocomplete="off" on:submit|preventDefault={submit}>
  <button
    class:dragover={dragOver}
    class="dp-dropzone"
    class:filled={files.length > 0}
    type="button"
    disabled={busy}
    on:click={() => fileInput?.click()}
    on:dragover|preventDefault={() => (dragOver = true)}
    on:dragleave={() => (dragOver = false)}
    on:drop|preventDefault|stopPropagation={(event) => {
      dragOver = false;
      addFiles(event.dataTransfer?.files);
    }}
  >
    <Icon name="upload" size={22} />
    <span>{files.length ? "Add more files" : "Drop files here or choose them"}</span>
    {#if !files.length}<small>PDF, EPUB, DOCX, ODT, RTF, HTML, FB2, CSV, MSG, TXT</small>{/if}
  </button>
  <input bind:this={fileInput} type="file" multiple hidden accept={ACCEPTED_DOCUMENT_TYPES} on:change={(event) => addFiles(event.currentTarget.files)} />

  {#if files.length}
    <ul class="dp-selected-files" aria-label="Files to import">
      {#each files as file (file)}
        <li>
          <span>{file.name}</span>
          <button class="dp-icon-btn" type="button" disabled={busy} title="Leave out" aria-label={`Leave out ${file.name}`} on:click={() => removeFile(file)}>
            <Icon name="close" size={15} />
          </button>
        </li>
      {/each}
    </ul>
  {/if}

  {#if collections.length}
    <div class="dp-field">
      <label for="docproc-collection">Collection</label>
      <select id="docproc-collection" bind:value={collection} disabled={busy}>
        <option value="">None</option>
        {#each collections as item (item.id)}<option value={item.id}>{item.name}</option>{/each}
      </select>
      {#if collection && !forAgent}<small>Files in a collection wait until you process the collection.</small>{/if}
    </div>
  {/if}

  {#if hasSelectedPdf}
    <fieldset class="dp-reader">
      <legend>Who reads the pages?</legend>
      <label>
        <input type="radio" name="reader" checked={settings.reader === "agent"} on:change={() => set("reader", "agent")} />
        <span>My AI agent <small>It works through MCP and needs no model here.</small></span>
      </label>
      <label>
        <input type="radio" name="reader" checked={settings.reader !== "agent"} on:change={() => set("reader", "model")} />
        <span>A model <small>{models.length ? "Carlina sends the pages to it." : "None is set up yet. Add one in Settings → Models."}</small></span>
      </label>
    </fieldset>
  {/if}

  {#if hasSelectedPdf && !forAgent}
  <div class="dp-field">
    <label for="docproc-processing-profile">Processing profile</label>
    <select
      id="docproc-processing-profile"
      value={settings.processing_profile}
      aria-describedby="docproc-processing-profile-summary"
      on:change={(event) => setProfile(event.currentTarget.value === "book_quality" ? "book_quality" : "custom")}
    >
      <option value="book_quality">Book quality (recommended)</option>
      <option value="custom">Custom</option>
    </select>
    <small id="docproc-processing-profile-summary">{profileSummary}</small>
  </div>

  <div class="dp-field">
    <label for="docproc-engine-select">Extraction engine</label>
    <select id="docproc-engine-select" value={settings.engine} on:change={(event) => set("engine", event.currentTarget.value)}>
      <option value="auto">Best available</option>
      {#each engines.filter((item) => item.id !== "auto") as item (item.id)}
        <option value={item.id}>{item.name}</option>
      {/each}
    </select>
  </div>

  <fieldset class="dp-models">
    <legend>Models</legend>
    <div class="dp-option-grid">
      <label>
        <span>Extraction model</span>
        <select value={settings.parsing_model} on:change={(event) => set("parsing_model", event.currentTarget.value)}>
          {#each Object.entries(modelsByProvider) as [provider, providerModels]}
            <optgroup label={provider}>
              {#each providerModels as model}
                <option value={model.id} disabled={parsingNeedsVision && !model.supports_vision}>{model.name}{model.supports_vision ? "" : " (no vision)"}</option>
              {/each}
            </optgroup>
          {/each}
        </select>
      </label>
      <label>
        <span>Metadata model</span>
        <select value={settings.metadata_model} on:change={(event) => set("metadata_model", event.currentTarget.value)}>
          {#each Object.entries(modelsByProvider) as [provider, providerModels]}
            <optgroup label={provider}>
              {#each providerModels as model}
                <option value={model.id} disabled={metadataNeedsVision && !model.supports_vision}>{model.name}{model.supports_vision ? "" : " (no vision)"}</option>
              {/each}
            </optgroup>
          {/each}
        </select>
      </label>
      {#if reasoningLevels(settings.parsing_model).length}
        <label>
          <span>Extraction reasoning</span>
          <select
            value={reasoningValue("parsing", settings.parsing_model)}
            on:change={(event) => saveReasoningSetting("parsing", settings.parsing_model, event.currentTarget.value)}
          >
            <option value="default">Model default</option>
            {#each reasoningLevels(settings.parsing_model) as level}
              <option value={level}>{level === "xhigh" ? "Extra high" : level.charAt(0).toUpperCase() + level.slice(1)}</option>
            {/each}
          </select>
        </label>
      {/if}
      {#if reasoningLevels(settings.metadata_model).length}
        <label>
          <span>Metadata reasoning</span>
          <select
            value={reasoningValue("metadata", settings.metadata_model)}
            on:change={(event) => saveReasoningSetting("metadata", settings.metadata_model, event.currentTarget.value)}
          >
            <option value="default">Model default</option>
            {#each reasoningLevels(settings.metadata_model) as level}
              <option value={level}>{level === "xhigh" ? "Extra high" : level.charAt(0).toUpperCase() + level.slice(1)}</option>
            {/each}
          </select>
        </label>
      {/if}
    </div>
  </fieldset>

  <details class="dp-import-options">
  <summary>More options</summary>
  {#if engine === "auto" || engine === "llm_vision"}
    <details class="dp-option-group" open>
      <summary><Icon name="file" size={16} /> PDF Cleanup</summary>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.removehf} on:change={(event) => set("removehf", event.currentTarget.checked)} /> Remove headers and footers</label>
        <label><input type="checkbox" checked={settings.ignore_footnotes} on:change={(event) => set("ignore_footnotes", event.currentTarget.checked)} /> Ignore footnotes</label>
        <label class:disabled={settings.ignore_footnotes}><input type="checkbox" disabled={settings.ignore_footnotes} checked={settings.simple_footnotes} on:change={(event) => set("simple_footnotes", event.currentTarget.checked)} /> Simple footnotes</label>
        <label><input type="checkbox" checked={settings.prompt_cache} on:change={(event) => set("prompt_cache", event.currentTarget.checked)} /> Cache stable prompt context</label>
        <label><input type="checkbox" checked={settings.append_previous} disabled={settings.parallel_pages > 1} on:change={(event) => set("append_previous", event.currentTarget.checked)} /> Include previous page context</label>
        <label><input type="checkbox" checked={settings.evaluate_pdf} on:change={(event) => set("evaluate_pdf", event.currentTarget.checked)} /> Optional two-pass evaluation</label>
        <label><input type="checkbox" checked={settings.llm_boundary_merge} on:change={(event) => set("llm_boundary_merge", event.currentTarget.checked)} /> Optional visual boundary correction</label>
        <label><input type="checkbox" checked={settings.store_debug_artifacts} on:change={(event) => set("store_debug_artifacts", event.currentTarget.checked)} /> Store debug artifacts</label>
      </div>
    </details>

    <details class="dp-option-group" open>
      <summary><Icon name="logs" size={16} /> Metadata</summary>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.metadata_prepass} on:change={(event) => set("metadata_prepass", event.currentTarget.checked)} /> Metadata pre-pass</label>
      </div>
      <div class="dp-option-row">
        <label>
          <span>Start pages</span>
          <input type="number" min="1" max="100" disabled={!settings.metadata_prepass} value={settings.metadata_pages} on:input={(event) => set("metadata_pages", Number(event.currentTarget.value))} />
        </label>
        <label>
          <span>End pages</span>
          <input type="number" min="0" max="100" disabled={!settings.metadata_prepass} value={settings.metadata_end_pages} on:input={(event) => set("metadata_end_pages", Number(event.currentTarget.value))} />
        </label>
      </div>
      <small>The start and end metadata windows read the whole source document. The output page range below controls extracted content only.</small>
      <div class="dp-check-grid">
        <label class:disabled={!settings.metadata_prepass || !settings.skip_cropping}>
          <input
            type="checkbox"
            checked={settings.metadata_delete_flagged_pages}
            disabled={!settings.metadata_prepass || !settings.skip_cropping}
            on:change={(event) => set("metadata_delete_flagged_pages", event.currentTarget.checked)}
          />
          Delete flagged pages when crop review is skipped
        </label>
      </div>
    </details>

    <details class="dp-option-group" open>
      <summary><Icon name="crop" size={16} /> Images and Cropping</summary>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.extract_images} on:change={(event) => set("extract_images", event.currentTarget.checked)} /> Extract images</label>
        <label class:disabled={!settings.extract_images}><input type="checkbox" disabled={!settings.extract_images} checked={settings.correct_images} on:change={(event) => set("correct_images", event.currentTarget.checked)} /> Manual bounding-box review</label>
        <label><input type="checkbox" checked={settings.skip_cropping} on:change={(event) => set("skip_cropping", event.currentTarget.checked)} /> Skip crop review</label>
      </div>
    </details>

    <details class="dp-option-group">
      <summary><Icon name="activity" size={16} /> Concurrency</summary>
      <div class="dp-option-grid">
        <label>
          <span>Parallel pages</span>
          <input type="number" min="1" max="10" value={settings.parallel_pages} on:input={(event) => set("parallel_pages", Number(event.currentTarget.value))} />
        </label>
        <label>
          <span>Page range</span>
          <input type="text" value={settings.page_range} placeholder="1-5, 8, 11-13" on:input={(event) => set("page_range", event.currentTarget.value)} />
        </label>
      </div>
    </details>
  {/if}

  {#if engine === "marker"}
    <details class="dp-option-group" open>
      <summary><Icon name="settings" size={16} /> Marker</summary>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.marker_force_ocr} on:change={(event) => set("marker_force_ocr", event.currentTarget.checked)} /> Force OCR</label>
        <label><input type="checkbox" checked={settings.marker_paginate_output} on:change={(event) => set("marker_paginate_output", event.currentTarget.checked)} /> Paginate output</label>
      </div>
    </details>
  {/if}

  {#if engine === "pymupdf"}
    <details class="dp-option-group" open>
      <summary><Icon name="settings" size={16} /> PyMuPDF</summary>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.pymupdf_use_ocr} on:change={(event) => set("pymupdf_use_ocr", event.currentTarget.checked)} /> Use standalone OCR</label>
        <label><input type="checkbox" checked={settings.pymupdf_force_ocr} on:change={(event) => set("pymupdf_force_ocr", event.currentTarget.checked)} /> Force OCR</label>
        <label><input type="checkbox" checked={settings.pymupdf_paginate_output} on:change={(event) => set("pymupdf_paginate_output", event.currentTarget.checked)} /> Paginate output</label>
        <label><input type="checkbox" checked={settings.pymupdf_exclude_footers} on:change={(event) => set("pymupdf_exclude_footers", event.currentTarget.checked)} /> Exclude footers</label>
        <label><input type="checkbox" checked={settings.pymupdf_embed_images} on:change={(event) => set("pymupdf_embed_images", event.currentTarget.checked)} /> Embed images</label>
      </div>
    </details>
  {/if}

  {#if engine === "paddleocr"}
    <details class="dp-option-group" open>
      <summary><Icon name="settings" size={16} /> PaddleOCR</summary>
      <div class="dp-option-grid">
        <label>
          <span>Batch size</span>
          <input type="number" min="1" max="50" value={settings.paddle_batch_size} on:input={(event) => set("paddle_batch_size", Number(event.currentTarget.value))} />
        </label>
        <label>
          <span>Layout mode</span>
          <select value={settings.paddle_layout_shape_mode} on:change={(event) => set("paddle_layout_shape_mode", event.currentTarget.value)}>
            <option value="auto">Auto</option>
            <option value="rectangle">Rectangle</option>
            <option value="polygon">Polygon</option>
          </select>
        </label>
      </div>
      <div class="dp-check-grid">
        <label><input type="checkbox" checked={settings.paddle_use_doc_unwarping} on:change={(event) => set("paddle_use_doc_unwarping", event.currentTarget.checked)} /> Document unwarping</label>
        <label><input type="checkbox" checked={settings.paddle_use_doc_orientation_classify} on:change={(event) => set("paddle_use_doc_orientation_classify", event.currentTarget.checked)} /> Orientation classification</label>
        <label><input type="checkbox" checked={settings.paddle_remove_hf} on:change={(event) => set("paddle_remove_hf", event.currentTarget.checked)} /> Remove headers and footers</label>
        <label><input type="checkbox" checked={settings.paddle_preserve_footnotes} on:change={(event) => set("paddle_preserve_footnotes", event.currentTarget.checked)} /> Preserve footnotes</label>
        <label><input type="checkbox" checked={settings.paddle_chart_rec} on:change={(event) => set("paddle_chart_rec", event.currentTarget.checked)} /> Chart recognition</label>
        <label><input type="checkbox" checked={settings.paddle_seal_rec} on:change={(event) => set("paddle_seal_rec", event.currentTarget.checked)} /> Seal recognition</label>
        <label><input type="checkbox" checked={settings.paddle_merge_tables} on:change={(event) => set("paddle_merge_tables", event.currentTarget.checked)} /> Merge tables</label>
        <label><input type="checkbox" checked={settings.paddle_relevel_titles} on:change={(event) => set("paddle_relevel_titles", event.currentTarget.checked)} /> Re-level titles</label>
        <label><input type="checkbox" checked={settings.paddle_concatenate_pages} on:change={(event) => set("paddle_concatenate_pages", event.currentTarget.checked)} /> Concatenate pages</label>
      </div>
    </details>
  {/if}
  </details>
  {/if}

  <div class="dp-import-actions">
    {#if problem || reasoningProblem}
      <p class="dp-inline-error" role="alert"><Icon name="warning" size={15} /> {problem || reasoningProblem}</p>
    {/if}
    <button class="button dp-primary-action" type="submit" disabled={!files.length || busy}>
      {#if busy}<Icon name="refresh" size={16} class="dp-spin" />{/if}
      {busy ? "Importing…" : forAgent ? "Import for my agent" : hasSelectedPdf && !collection ? "Import and read" : "Import"}
    </button>
    <p class="dp-sr-only" role="status">{busy ? "Importing. Please wait." : ""}</p>
  </div>
</form>
