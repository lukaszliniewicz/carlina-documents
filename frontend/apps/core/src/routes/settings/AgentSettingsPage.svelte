<script lang="ts">
  import type { FrontendApiClient, FrontendBootstrap } from "@carlina/sdk";
  import { PageHeader } from "@carlina/ui";

  import McpConnectionPanel from "../../components/McpConnectionPanel.svelte";

  interface Props {
    api: FrontendApiClient;
    bootstrap: FrontendBootstrap;
  }

  let { api, bootstrap }: Props = $props();
</script>

<div class="agent-settings-page">
  <PageHeader
    title="AI agents"
    description="An agent reads and translates with its own model. Carlina gives it the work, checks the answers and keeps the results."
  />
  {#if bootstrap.user.is_admin}
    <McpConnectionPanel {api} />
  {:else}
    <p>An administrator has to connect agents to this account.</p>
  {/if}
</div>

<style>
  .agent-settings-page {
    width: min(calc(100% - 2rem), 62rem);
    margin: 0 auto;
    padding: 2rem 0 4rem;
  }
</style>
