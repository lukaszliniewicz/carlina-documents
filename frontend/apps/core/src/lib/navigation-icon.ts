import type { IconName } from "@carlina/ui";

const SUPPORTED: IconName[] = ["activity", "book", "chat", "logs", "settings", "workspaces"];

/** The server names the icon of a destination; one that the shell lacks gets the general icon. */
export function navigationIcon(value: string): IconName {
  return SUPPORTED.find((name) => name === value) ?? "workspaces";
}
