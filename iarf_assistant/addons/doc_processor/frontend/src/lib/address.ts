/** Addresses inside the library, so that a document can be linked, reloaded and left with Back. */

const BASE = "/addons/doc_processor/";

export type DocumentView = "text" | "markdown" | "details" | "issues";

export interface LibraryAddress {
  collection: string | null;
  document: string | null;
  view: DocumentView;
  /** A step that an agent asked its owner to do. */
  review: "crop" | "images" | null;
  reviewed: string | null;
}

const VIEWS: DocumentView[] = ["text", "markdown", "details", "issues"];

/** A damaged address leads to the library, which has to open all the same. */
function decoded(part: string): string | null {
  try {
    return decodeURIComponent(part);
  } catch {
    return null;
  }
}

export function readAddress(path: string): LibraryAddress {
  const url = new URL(path || BASE, window.location.origin);
  const [kind, id = ""] = url.pathname.replace(BASE, "").split("/");
  const named = (name: string) => (kind === name && id ? decoded(id) : null);
  const query = url.searchParams;
  const review = query.get("review");
  const view = query.get("view") as DocumentView;
  const reviewed = review === "crop" || review === "images" ? query.get("document_id") : null;
  return {
    collection: named("collections") || query.get("collection"),
    document: named("documents") || (reviewed ? null : query.get("document_id")),
    view: VIEWS.includes(view) ? view : "text",
    review: reviewed ? (review as "crop" | "images") : null,
    reviewed
  };
}

export function libraryAddress(collection: string | null = null): string {
  return collection ? `${BASE}collections/${encodeURIComponent(collection)}` : BASE;
}

export function documentAddress(
  id: string,
  { view = "text", collection = null }: { view?: DocumentView; collection?: string | null } = {}
): string {
  const query = new URLSearchParams();
  if (view !== "text") query.set("view", view);
  if (collection) query.set("collection", collection);
  const text = query.toString();
  return `${BASE}documents/${encodeURIComponent(id)}${text ? `?${text}` : ""}`;
}
