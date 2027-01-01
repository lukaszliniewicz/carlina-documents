/** What the owner can paste to an agent, which then works through Carlina's MCP tools. */
export function agentRequest(project, { retranslation = false } = {}) {
  const which = `the translation project "${project?.name || "Translation"}" (project_id ${project?.id || ""})`;
  return retranslation
    ? `In Carlina, carry out the open retranslation requests of ${which}. Read them with carlina_translator_get. If one has no research yet, submit yours first with carlina_translator_research_dossier_submit. Start each one with carlina_translator_start in passive mode and its retranslation_request_id, then claim and submit its packets.`
    : `In Carlina, translate the remaining blocks of ${which}. Start with carlina_translator_start in passive mode, then claim and submit the packets until the job is completed.`;
}

const REASONS = {
  "retranslation-await-external": "This request waits for a research dossier. Attach one first.",
  "retranslation-dossier": "The dossier does not cover all blocks of this request.",
  "retranslation-operation-conflict": "A run for this request is still going on.",
  "retranslation-recovery-conflict": "The run of this request has ended and left nothing to go on with. Close it and select the blocks again.",
  "retranslation-source-plan-conflict": "The blocks of this project changed after the request. Close it and select the blocks again.",
  "retranslation-terminal": "This request is closed already.",
  "retranslation-version-conflict": "The request changed in the meantime. You see it as it is now.",
  "window-model-unselected": "No translation model is chosen. Choose one in the settings, or give the work to your agent."
};

export function requestProblem(caught, fallback) {
  return REASONS[caught?.code] || REASONS[caught?.payload?.code] || caught?.message || fallback;
}
