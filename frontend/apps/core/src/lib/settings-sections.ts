import type { SettingsSection } from "./model-settings.ts";

export interface SettingsLink {
  id: SettingsSection;
  label: string;
  href: string;
}

/** The pages of the settings that a person can open, in their order. */
export function settingsSections(isAdmin: boolean, documents: boolean): SettingsLink[] {
  const agents: SettingsLink = { id: "agents", label: "AI agents", href: "/settings/agents" };
  const administration: SettingsLink[] = [
    { id: "guidance", label: "Guidance", href: "/settings/guidance" },
    { id: "policy", label: "Policy", href: "/settings/policy" },
  ];
  const shared: SettingsLink[] = [
    { id: "models", label: "Models", href: "/settings/models" },
    { id: "routing", label: "Default models", href: "/settings/routing" },
    { id: "sharing", label: "Sharing", href: "/settings/sharing" },
    { id: "addons", label: "Addons", href: "/settings/addons" },
  ];
  if (documents) {
    return [
      ...(isAdmin ? [agents] : []),
      ...shared,
      { id: "profile", label: "Profile", href: "/settings/profile" },
    ];
  }
  return [
    { id: "profile", label: "Profile", href: "/settings" },
    ...(isAdmin ? administration : []),
    ...shared,
    ...(isAdmin
      ? [{ id: "administration" as const, label: "Administration", href: "/settings/administration" }]
      : []),
  ];
}
