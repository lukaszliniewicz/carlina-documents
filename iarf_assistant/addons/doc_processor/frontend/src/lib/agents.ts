import type { AgentState, ProcessedDocument } from "./types";

/** What the owner can paste to an agent, which then works through the MCP tools. */
export function agentRequest(document: ProcessedDocument): string {
  const name = document.metadata?.title || document.filename;
  const which = `"${name}" (document_id ${document.id})`;
  return document.status === "created"
    ? `In Carlina, extract the document ${which}. Start with carlina_document_start in passive mode, read the page images yourself, then claim and submit the packets until the job is completed.`
    : `In Carlina, continue the extraction of ${which}. Look at it with carlina_document_get, read the page images yourself, then claim and submit the packets until the job is completed.`;
}

/** Whether nothing goes on until an agent takes the work. */
export function waitsForAgent(document: ProcessedDocument): boolean {
  return document.agent?.state === "waiting";
}

export function agentStatus(agent: AgentState): string {
  return agent.state === "waiting" ? "Waiting for an AI agent" : "An AI agent is reading";
}

export function lastActivity(agent: AgentState): string {
  if (!agent.last_activity_at) return "No agent has taken it yet";
  const date = new Date(agent.last_activity_at);
  const today = date.toDateString() === new Date().toDateString();
  const when = today
    ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  return `Last activity ${when}`;
}
