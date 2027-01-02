<script lang="ts">
  import { Button, Dialog } from "@carlina/ui";

  export let busy = false;
  export let problem = "";
  export let oncreate: (name: string) => void;
  export let onclose: () => void;

  let name = "";

  function create() {
    if (name.trim() && !busy) oncreate(name.trim());
  }
</script>

<Dialog
  open
  title="New collection"
  description="A collection keeps documents together, such as the volumes of a series, and can process and export them in one go."
  size="sm"
  onclose={() => { if (!busy) onclose(); }}
>
  <form class="dp-field" on:submit|preventDefault={create}>
    <label for="dp-collection-name">Name</label>
    <input id="dp-collection-name" type="text" maxlength="255" autocomplete="off" bind:value={name} disabled={busy} />
    {#if problem}<p class="dp-inline-error" role="alert">{problem}</p>{/if}
  </form>
  {#snippet footer()}
    <Button variant="quiet" disabled={busy} onclick={onclose}>Cancel</Button>
    <Button disabled={busy || !name.trim()} onclick={create}>{busy ? "Creating…" : "Create collection"}</Button>
  {/snippet}
</Dialog>
