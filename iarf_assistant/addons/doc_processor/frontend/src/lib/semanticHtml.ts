export type SemanticContentPatch = {
  kind: "content";
  path: number[];
  tag: string;
  originalHtml: string;
  html: string;
};

export type EditableSemanticBlock = {
  /** An emptied paragraph goes, unless its place matters. */
  removable: boolean;
  /** How many elements its parent has; the last one stays, even when it is empty. */
  siblings: number;
  id: string;
  path: number[];
  tag: string;
  html: string;
};

export type HeadingNavigationTarget = {
  key: string;
  path: number[];
  index: number;
  tag: string;
  text: string;
  /** Present only when unique in the source document. */
  elementId?: string;
};

type DocumentHtmlPayload = {
  output_html?: string | null;
  preview_html?: string | null;
};

/** The canonical extraction is the only safe base for an edit/save cycle. */
export function editorHtmlFromDocument(document: DocumentHtmlPayload): string {
  return document.output_html || document.preview_html || "";
}

/** Restore list markers in the preview without changing the extraction or editor. */
export function previewHtmlWithListMarkers(html: string): string {
  if (!/<ol[\s>]/i.test(html)) return html;
  const parsed = parseSource(html);
  const styles = new Map([
    ["a", "lower-alpha"], ["A", "upper-alpha"], ["i", "lower-roman"], ["I", "upper-roman"]
  ]);
  for (const list of Array.from(parsed.document.querySelectorAll("ol"))) {
    // HTML type selectors fold case; a private data attribute preserves a/A and i/I.
    list.setAttribute("data-dp-list-style", styles.get(list.getAttribute("type") || "") || "decimal");
  }
  return serializeDocument(parsed.document, parsed.fullDocument);
}

const EDITABLE_TEXT_CONTAINERS = new Set([
  "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "td", "th", "figcaption", "aside"
]);

function pathFor(node: Element, root: Element): number[] {
  const path: number[] = [];
  let current: Element | null = node;
  while (current && current !== root) {
    const parent: Element | null = current.parentElement;
    if (!parent) return [];
    const index = Array.prototype.indexOf.call(parent.children, current) as number;
    if (index < 0) return [];
    path.unshift(index);
    current = parent;
  }
  return current === root ? path : [];
}

function elementAtPath(root: Element, path: number[]): Element | null {
  let current: Element = root;
  for (const index of path) {
    const next = current.children.item(index);
    if (!next) return null;
    current = next;
  }
  return current;
}

export function headingNavigationTargets(sourceHtml: string): HeadingNavigationTarget[] {
  const document = parseSource(sourceHtml).document;
  const root = document.body;
  const idCounts = new Map<string, number>();
  for (const element of Array.from(root.querySelectorAll("[id]"))) {
    const id = element.id.trim();
    if (id) idCounts.set(id, (idCounts.get(id) || 0) + 1);
  }
  return Array.from(root.querySelectorAll("h1,h2,h3,h4,h5,h6")).map((heading, index) => {
    const path = pathFor(heading, root);
    const id = heading.id.trim();
    return {
      key: `heading:${path.join(".")}:${index}`,
      path,
      index,
      tag: heading.tagName.toLowerCase(),
      text: headingNavigationText(heading),
      ...(id && idCounts.get(id) === 1 ? { elementId: id } : {})
    };
  });
}

export function findHeadingInPreview(
  previewRoot: Element,
  target: HeadingNavigationTarget
): Element | null {
  const headings = Array.from(previewRoot.querySelectorAll("h1,h2,h3,h4,h5,h6"));
  if (target.elementId) {
    const byId = headings.find((heading) => heading.id === target.elementId);
    if (byId) return byId;
  }
  const byPath = elementAtPath(previewRoot, target.path);
  if (byPath?.tagName.toLowerCase() === target.tag) return byPath;
  const byIndex = headings[target.index];
  return byIndex?.tagName.toLowerCase() === target.tag ? byIndex : null;
}

export function scrollHeadingInPreview(
  previewRoot: Element,
  target: HeadingNavigationTarget
): boolean {
  const heading = findHeadingInPreview(previewRoot, target);
  if (!heading) return false;
  heading.scrollIntoView({ behavior: "smooth", block: "start" });
  return true;
}

type ParsedSource = {
  document: Document;
  fullDocument: boolean;
};

function parseSource(html: string): ParsedSource {
  const fullDocument = /^\s*(?:<!doctype[^>]*>\s*)?<html[\s>]/i.test(html)
    || /^\s*<!doctype/i.test(html);
  return { document: new DOMParser().parseFromString(html, "text/html"), fullDocument };
}

/** Parse what stands inside a block. A whole document would lose a leading space or comment. */
function parseContents(html: string): Element {
  const container = document.implementation.createHTMLDocument("").createElement("div");
  container.innerHTML = html;
  return container;
}

function headingNavigationText(heading: Element): string {
  const clone = heading.cloneNode(true) as Element;
  for (const subtitle of Array.from(clone.querySelectorAll("span.subtitle"))) {
    subtitle.insertAdjacentText("beforebegin", " ");
  }
  return (clone.textContent || "").replace(/\s+/g, " ").trim();
}

function templateAwareChildNodes(node: Node): Node[] {
  if (node instanceof HTMLTemplateElement) {
    return Array.from(node.content.childNodes);
  }
  return Array.from(node.childNodes);
}

function inlineTopology(node: Node): string {
  // Words may come and go, also all words between two elements.
  if (node.nodeType === Node.TEXT_NODE) return "";
  if (node.nodeType === Node.COMMENT_NODE) return `#comment:${node.nodeValue || ""}`;
  if (node.nodeType !== Node.ELEMENT_NODE) return `#node:${node.nodeType}`;
  const element = node as Element;
  const attributes = Array.from(element.attributes)
    .map((attribute) => `${attribute.namespaceURI || ""}:${attribute.name}=${JSON.stringify(attribute.value)}`)
    .sort()
    .join("|");
  return `<${element.namespaceURI || ""}:${element.tagName.toLowerCase()} ${attributes}>${templateAwareChildNodes(element).map(inlineTopology).join("")}</${element.tagName.toLowerCase()}>`;
}

const NOTE_REFERENCES = 'a[role~="doc-noteref"], a.footnote-ref, a[epub\\:type~="noteref"]';

function validateTextOnlyPatch(patch: SemanticContentPatch): string | null {
  const original = parseContents(patch.originalHtml);
  const next = parseContents(patch.html);
  if (inlineTopology(original) !== inlineTopology(next)) {
    return `The ${patch.tag} edit changes inline elements, attributes, links, IDs, roles, EPUB/XML/data attributes, or template structure. Only text-node corrections are allowed.`;
  }
  const references = Array.from(original.querySelectorAll(NOTE_REFERENCES));
  const lost = Array.from(next.querySelectorAll(NOTE_REFERENCES))
    .findIndex((reference, index) => !reference.textContent?.trim() && references[index].textContent?.trim());
  return lost < 0
    ? null
    : `A note reference needs its number or sign, so that readers can find the note. It was "${references[lost].textContent?.trim()}".`;
}

/** Whether nothing is left in a block, not even an element or a comment. */
export function isEmptied(html: string): boolean {
  const next = parseContents(html);
  return !next.textContent?.trim()
    && Array.from(next.childNodes).every((node) => node.nodeType === Node.TEXT_NODE);
}

/** A link may lead to a paragraph, a figure gives it a meaning, or it is all its parent has. */
function mayBeRemoved(element: Element): boolean {
  return element.tagName.toLowerCase() === "p"
    && !element.id
    && !element.closest("figure")
    && (element.parentElement?.children.length ?? 0) > 1;
}

/** Say which of the emptied blocks will go when these changes are saved. */
export function removedBlocks(
  patches: Map<string, SemanticContentPatch>,
  originals: Map<string, EditableSemanticBlock>
): EditableSemanticBlock[] {
  const left = new Map<string, number>();
  return Array.from(patches).flatMap(([id, patch]) => {
    const block = originals.get(id);
    if (!block?.removable || !isEmptied(patch.html)) return [];
    const parent = block.path.slice(0, -1).join(" ");
    const siblings = left.get(parent) ?? block.siblings;
    left.set(parent, siblings - 1);
    return siblings > 1 ? [block] : [];
  });
}

/** Follow a place in the document when other elements before it have gone. */
export function pathWithout(path: number[], removed: EditableSemanticBlock[]): number[] {
  return path.map((index, depth) => index - removed.filter(({ path: gone }) => (
    gone.length === depth + 1
    && gone[depth] < index
    && gone.slice(0, depth).every((step, at) => step === path[at])
  )).length);
}

/** Find a block of the source. The preview draws a diagram in place of its labels. */
export function findBlockInPreview(previewRoot: Element, path: number[], tag: string): HTMLElement | null {
  const drawn = path
    .map((_, depth) => elementAtPath(previewRoot, path.slice(0, depth)))
    .find((element) => element?.matches("figure.diagram-rendered-v1"));
  const caption = tag === "figcaption" ? drawn?.querySelector(":scope > figcaption") : null;
  const element = caption || drawn || elementAtPath(previewRoot, path);
  return element instanceof HTMLElement && element !== previewRoot ? element : null;
}

export type TextRun = { text: string; context: string };

/**
 * List the separate pieces of text of a block, and the text each has now.
 * The original decides which pieces there are, so an emptied one stays.
 */
export function textRuns(originalHtml: string, html: string): TextRun[] {
  const current = textSlots(parseContents(html));
  return Array.from(textSlots(parseContents(originalHtml)))
    .filter(([, node]) => node.data.trim())
    .map(([slot, node]) => {
      const tag = node.parentElement?.tagName.toLowerCase() || "";
      const context = tag === "a" ? "Link text" : ["em", "i"].includes(tag) ? "Italic text" : ["strong", "b"].includes(tag) ? "Bold text" : "";
      return { text: current.get(slot)?.data ?? "", context };
    });
}

export function replaceTextRuns(originalHtml: string, texts: string[]): string {
  const root = parseContents(originalHtml);
  Array.from(textSlots(root).values())
    .filter((node) => node.data.trim())
    .forEach((node, index) => { node.data = texts[index] ?? node.data; });
  return root.innerHTML;
}

/** Key each text by its place among the elements, which no correction changes. */
function textSlots(root: Element): Map<string, Text> {
  const slots = new Map<string, Text>();
  const walk = (parent: Node, prefix: string) => {
    let position = 0;
    for (const child of Array.from(parent.childNodes)) {
      if (child.nodeType === Node.TEXT_NODE) {
        slots.set(`${prefix}${position}`, child as Text);
      } else {
        walk(child, `${prefix}${position}.`);
        position += 1;
      }
    }
  };
  walk(root, "");
  return slots;
}

function serializeDocument(document: Document, fullDocument: boolean): string {
  if (!fullDocument) return document.body.innerHTML;
  const doctype = document.doctype;
  if (!doctype) return document.documentElement.outerHTML;
  const publicId = doctype.publicId ? ` PUBLIC "${doctype.publicId}"` : "";
  const systemId = doctype.systemId
    ? `${publicId ? "" : " SYSTEM"} "${doctype.systemId}"`
    : "";
  return `<!DOCTYPE ${doctype.name}${publicId}${systemId}>${document.documentElement.outerHTML}`;
}

/**
 * Return only leaf text containers. Their surrounding list/table/figure/
 * endnote structure is never presented as an editable block, so an edit can
 * be applied to the original DOM without rehoming semantic containers.
 */
export function editableSemanticBlocks(originalHtml: string): EditableSemanticBlock[] {
  const document = parseSource(originalHtml).document;
  const root = document.body;
  return Array.from(root.querySelectorAll("*"))
    .filter((node) => EDITABLE_TEXT_CONTAINERS.has(node.tagName.toLowerCase()))
    .filter((node) => !node.querySelector(Array.from(EDITABLE_TEXT_CONTAINERS).join(",")))
    .map((node, index) => ({
      id: `semantic-block-${index}`,
      path: pathFor(node, root),
      tag: node.tagName.toLowerCase(),
      html: node.innerHTML,
      removable: mayBeRemoved(node),
      siblings: node.parentElement?.children.length ?? 1
    }));
}

export function changedContentPatches(
  originalHtml: string,
  blocks: EditableSemanticBlock[]
): SemanticContentPatch[] {
  const document = parseSource(originalHtml).document;
  const root = document.body;
  return blocks.flatMap((block) => {
    const target = elementAtPath(root, block.path);
    if (!target || target.tagName.toLowerCase() !== block.tag || target.innerHTML === block.html) {
      return [];
    }
    return [{
      kind: "content" as const,
      path: block.path,
      tag: block.tag,
      originalHtml: target.innerHTML,
      html: block.html
    }];
  });
}

export function validateContentPatches(patches: SemanticContentPatch[]): string | null {
  for (const patch of patches) {
    const error = validateTextOnlyPatch(patch);
    if (error) return error;
  }
  return null;
}

/**
 * Apply only content patches to a fresh parse of the original. A zero-patch
 * save is byte-identical by construction; non-zero patches retain every
 * untouched element, attribute, ordering relationship, and endnote location.
 */
export function applyContentPatches(
  originalHtml: string,
  patches: SemanticContentPatch[]
): string {
  if (!patches.length) return originalHtml;
  const { document, fullDocument } = parseSource(originalHtml);
  const root = document.body;
  // Find every block first: removing one would move the places of the others.
  const edits = patches.map((patch) => {
    const topologyError = validateTextOnlyPatch(patch);
    if (topologyError) throw new Error(topologyError);
    const target = elementAtPath(root, patch.path);
    if (!target || target.tagName.toLowerCase() !== patch.tag || target.innerHTML !== patch.originalHtml) {
      throw new Error("The document structure changed while this edit was open. Reload the preview before saving.");
    }
    return { patch, target };
  });
  for (const { patch, target } of edits) {
    if (mayBeRemoved(target) && isEmptied(patch.html)) target.remove();
    else target.innerHTML = patch.html;
  }
  return serializeDocument(document, fullDocument);
}
