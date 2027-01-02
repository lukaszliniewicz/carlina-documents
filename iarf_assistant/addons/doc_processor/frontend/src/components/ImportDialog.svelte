<script lang="ts">
  import { Dialog } from "@carlina/ui";
  import type { DocumentProject, EngineOption, ModelOption, ProcessingSettings } from "../lib/types";
  import UploadPanel from "./UploadPanel.svelte";

  export let settings: ProcessingSettings;
  export let engines: EngineOption[] = [];
  export let models: ModelOption[] = [];
  export let collections: DocumentProject[] = [];
  export let collection = "";
  export let files: File[] = [];
  export let busy = false;
  export let problem = "";
  export let onclose: () => void;
</script>

<Dialog open title="Import documents" size="lg" onclose={() => { if (!busy) onclose(); }}>
  <UploadPanel bind:settings bind:files bind:problem bind:collection {engines} {models} {collections} {busy} on:upload />
</Dialog>
