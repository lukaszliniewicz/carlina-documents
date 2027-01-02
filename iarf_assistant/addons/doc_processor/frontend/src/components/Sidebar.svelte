<script lang="ts">
  import { createEventDispatcher, onMount } from "svelte";
  import type { DocumentProject, EngineOption, ModelOption, ProcessingSettings } from "../lib/types";
  import PromptSettingsPanel from "./PromptSettingsPanel.svelte";
  import UploadPanel from "./UploadPanel.svelte";

  export let engines: EngineOption[] = [];
  export let models: ModelOption[] = [];
  export let settings: ProcessingSettings;
  export let projects: DocumentProject[] = [];
  export let uploadBusy = false;
  export let promptSaving = false;
  let expanded = true;
  onMount(() => { expanded = window.innerWidth >= 900; });

  const dispatch = createEventDispatcher<{ openPromptStudio: void }>();
</script>

<aside class="dp-sidebar">
  <details class="dp-source-setup" bind:open={expanded}>
  <summary class="dp-sidebar-header"><strong>Import a document</strong></summary>
  <UploadPanel
    bind:settings
    {engines}
    {models}
    busy={uploadBusy}
    collections={projects}
    on:upload
  />

  <PromptSettingsPanel saving={promptSaving} on:open={() => dispatch("openPromptStudio")} />
  </details>
</aside>
