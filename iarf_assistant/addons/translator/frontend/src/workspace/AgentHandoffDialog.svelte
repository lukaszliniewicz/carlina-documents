<script>
  import { Dialog } from "@carlina/ui";

  export let open = false;
  export let request = "";
  export let onClose = () => {};
  // Without it there is no choice: an agent works on this project.
  export let onChooseModel = null;

  let copied = false;
  let copyError = "";
  let field;
  let attempt = 0;

  // What an earlier message reported says nothing about this one.
  $: forget(open, request);

  function forget() {
    attempt += 1;
    copied = false;
    copyError = "";
  }

  async function copy() {
    forget();
    const mine = attempt;
    try {
      await navigator.clipboard.writeText(request);
      if (mine === attempt) copied = true;
    } catch {
      if (mine !== attempt) return;
      field?.select();
      copyError = "Your browser did not allow copying. The text is selected, so you can copy it yourself.";
    }
  }
</script>

<Dialog
  {open}
  title="Who should translate?"
  description={onChooseModel
    ? "No translation model is chosen for this project, so Carlina cannot translate it by itself. Give the work to your agent, or choose a model."
    : "An agent translates this project. Give it the work with this message."}
  onclose={onClose}
  size="md"
>
  <div class="handoff">
    <label>
      Message for your agent
      <textarea bind:this={field} rows="5" readonly value={request}></textarea>
    </label>
    <p role="status">{copied ? "Copied. Paste it to your agent." : copyError}</p>
    <div class="actions">
      {#if onChooseModel}
        <button type="button" class="btn" on:click={onChooseModel}>Choose a model</button>
      {/if}
      <button type="button" class="btn primary" on:click={copy}>Copy message</button>
    </div>
  </div>
</Dialog>

<style>
  .handoff { display:grid; gap:.7rem; }
  label { display:grid; gap:.34rem; color:var(--color-ink-soft); font-size:.82rem; font-weight:650; }
  textarea { width:100%; box-sizing:border-box; resize:vertical; border:1px solid var(--color-rule-strong); padding:.56rem .62rem; background:var(--color-surface); color:var(--color-ink); font:inherit; font-weight:400; line-height:1.48; }
  p { min-height:1.2em; margin:0; color:var(--color-ink-muted); font-size:.8rem; }
  .actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:.45rem; }
  .btn { min-height:2.2rem; border:1px solid var(--color-rule); padding:.48rem .72rem; background:var(--color-surface); color:var(--color-ink); cursor:pointer; font:inherit; font-size:.8rem; font-weight:650; }
  .btn.primary { border-color:var(--color-active); background:var(--color-active); color:var(--color-surface); }
</style>
