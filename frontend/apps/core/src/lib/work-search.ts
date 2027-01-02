import {
  addonApplicationEnabled,
  createAddonApiClient,
  type FrontendApiClient,
  type FrontendBootstrap,
} from "@carlina/sdk";

/** A document of the library or a translation, as the search shows it. */
export interface FoundWork {
  id: string;
  label: string;
  detail: string;
  href: string;
}

interface ListedDocument {
  id: string;
  filename: string;
  metadata?: { title?: string | null; authors?: unknown } | null;
}

interface ListedTranslation {
  id: string;
  name: string;
  target_language?: string | null;
}

const LISTS: Record<string, { url: string; read: (item: never) => FoundWork }> = {
  doc_processor: {
    url: "/api/documents",
    read: ({ id, filename, metadata }: ListedDocument) => {
      const title = metadata?.title?.trim();
      return {
        id: `document:${id}`,
        label: title || filename,
        detail: title ? `Document, ${filename}` : "Document",
        href: `/addons/doc_processor/documents/${encodeURIComponent(id)}`,
      };
    },
  },
  translator: {
    url: "/api/projects",
    read: ({ id, name, target_language }: ListedTranslation) => ({
      id: `translation:${id}`,
      label: name,
      detail: target_language ? `Translation into ${target_language}` : "Translation",
      href: `/addons/translator/workspace/${encodeURIComponent(id)}`,
    }),
  },
};

/** List what a person works on, from each tool that is in use and answers. */
export async function listWork(
  bootstrap: Pick<FrontendBootstrap, "addons" | "feature_flags">,
  signal: AbortSignal,
  client: (addonId: string) => FrontendApiClient = (addonId) =>
    createAddonApiClient(window.location.origin, addonId),
): Promise<{ work: FoundWork[]; complete: boolean }> {
  const lists = bootstrap.addons
    .filter((addon) => addon.id in LISTS && addonApplicationEnabled(addon, bootstrap))
    .map(async ({ id }) =>
      (await client(id).request<never[]>(LISTS[id].url, { signal })).map(LISTS[id].read),
    );
  const answers = await Promise.allSettled(lists);
  return {
    work: answers.flatMap((answer) => (answer.status === "fulfilled" ? answer.value : [])),
    complete: answers.every((answer) => answer.status === "fulfilled"),
  };
}

/** Compare without capitals and accents. */
function plain(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLocaleLowerCase();
}

/** Keep the entries that have every word of a query, those whose name begins with it first. */
export function matching<T extends { label: string; detail: string }>(items: T[], query: string): T[] {
  const needle = plain(query.trim());
  if (!needle) return items;
  const words = needle.split(/\s+/);
  const found = items.filter((item) => {
    const text = plain(`${item.label} ${item.detail}`);
    return words.every((word) => text.includes(word));
  });
  const first = (item: T) => plain(item.label).startsWith(needle);
  return [...found.filter(first), ...found.filter((item) => !first(item))];
}
