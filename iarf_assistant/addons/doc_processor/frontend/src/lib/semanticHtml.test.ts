import { describe, expect, it, vi } from "vitest";
import { applyContentPatches, changedContentPatches, editableSemanticBlocks, editorHtmlFromDocument, findBlockInPreview, findHeadingInPreview, headingNavigationTargets, pathWithout, previewHtmlWithListMarkers, removedBlocks, replaceTextRuns, scrollHeadingInPreview, textRuns, validateContentPatches } from "./semanticHtml";

function patchFirstBlock(source: string, html: string) {
  const blocks = editableSemanticBlocks(source);
  const index = blocks.findIndex((block) => block.tag === "p");
  expect(index).toBeGreaterThanOrEqual(0);
  blocks[index] = { ...blocks[index], html };
  return changedContentPatches(source, blocks);
}

describe("semantic HTML text patches", () => {
  it("edits an accessibility description without changing captions, alt wording, graph code or description navigation", () => {
    const source = '<figure class="mermaid-diagram-v1" id="diagram1"><pre class="mermaid-template"><code>flowchart TD\nn1["{{a}}"]</code></pre><div class="mermaid-labels"><p id="diagram1--a">Source label</p></div><figcaption>Printed caption.</figcaption><p class="image-alt-v1">Short alternative.</p><p class="image-description-link"><a href="#diagram-description">Image description</a></p><div class="image-description-v1" id="diagram-description"><p>Source-grounded description.</p></div></figure>';
    const blocks = editableSemanticBlocks(source);
    const index = blocks.findIndex((block) => block.html === "Source-grounded description.");
    expect(index).toBeGreaterThanOrEqual(0);
    blocks[index] = { ...blocks[index], html: "Reviewed source-grounded description." };
    const patches = changedContentPatches(source, blocks);
    expect(validateContentPatches(patches)).toBeNull();
    const result = new DOMParser().parseFromString(applyContentPatches(source, patches), "text/html");
    expect(result.querySelector(".image-description-v1")?.textContent).toBe("Reviewed source-grounded description.");
    expect(result.querySelector(".image-alt-v1")?.textContent).toBe("Short alternative.");
    expect(result.querySelector(".image-description-link a")?.getAttribute("href")).toBe("#diagram-description");
    expect(result.querySelector(".mermaid-template code")?.textContent).toBe('flowchart TD\nn1["{{a}}"]');
    expect(result.querySelector("figcaption")?.textContent).toBe("Printed caption.");
  });
  it("keeps case-sensitive list types and counters in the preview without contaminating editor saves", () => {
    const source = '<ol type="a" start="4" reversed><li value="8">Peer<ol type="A"><li>Nested</li></ol></li></ol><ol type="i"><li>Roman</li></ol><ol type="I"><li>Upper Roman</li></ol>';
    const preview = new DOMParser().parseFromString(previewHtmlWithListMarkers(source), "text/html");
    expect(Array.from(preview.querySelectorAll("ol")).map((list) => list.dataset.dpListStyle)).toEqual([
      "lower-alpha", "upper-alpha", "lower-roman", "upper-roman"
    ]);
    expect(preview.querySelector("ol")?.getAttribute("start")).toBe("4");
    expect(preview.querySelector("ol")?.hasAttribute("reversed")).toBe(true);
    expect(preview.querySelector("li")?.getAttribute("value")).toBe("8");
    const editor = editorHtmlFromDocument({ output_html: source, preview_html: preview.body.innerHTML });
    expect(applyContentPatches(editor, [])).toBe(source);
  });

  it("navigates existing, missing, and duplicate heading IDs without mutating source HTML", () => {
    const source = '<main><h1 id="chapter-one">One<span class="subtitle">Part I</span></h1><h2>Untitled</h2><h2 id="duplicate">First duplicate</h2><h2 id="duplicate">Second duplicate</h2></main>';
    const targets = headingNavigationTargets(source);
    expect(targets.map((target) => target.key)).toEqual([
      "heading:0.0:0",
      "heading:0.1:1",
      "heading:0.2:2",
      "heading:0.3:3"
    ]);
    expect(targets.map((target) => target.elementId)).toEqual(["chapter-one", undefined, undefined, undefined]);
    expect(targets[0].text).toBe("One Part I");

    const preview = document.createElement("div");
    preview.innerHTML = source;
    for (const [index, target] of targets.entries()) {
      const heading = findHeadingInPreview(preview, target);
      expect(heading?.textContent).toBe(index === 0 ? "OnePart I" : target.text);
      const scrollIntoView = vi.fn();
      Object.defineProperty(heading as Element, "scrollIntoView", { value: scrollIntoView });
      expect(scrollHeadingInPreview(preview, target)).toBe(true);
      expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
    }
    expect(preview.innerHTML).toBe(source);
  });

  it("returns untouched source byte-for-byte", () => {
    const source = '<main xml:lang="en"><p data-source="scan">A <em>word</em>.</p></main>';
    expect(applyContentPatches(source, [])).toBe(source);
  });

  it("uses raw output rather than a normalized preview for an untouched editor save", () => {
    const output_html = '<main xml:lang="en"><p data-source="scanner">A  <em>word</em>.</p></main>';
    const preview_html = '<main lang="en"><p>A <em>word</em>.</p></main>';
    const editorHtml = editorHtmlFromDocument({ output_html, preview_html });
    expect(editorHtml).toBe(output_html);
    expect(applyContentPatches(editorHtml, [])).toBe(output_html);
  });

  it("preserves a full-document envelope on a text correction", () => {
    const source = '<!doctype html><html lang="en" xml:lang="en"><head><meta charset="utf-8"><title>Book</title><style>.chapter{font-weight:bold}</style></head><body class="book"><main epub:type="bodymatter"><p id="intro" data-source="scan">A <em class="term">word</em>.</p><section id="notes" epub:type="endnotes" role="doc-endnotes"><aside id="fn-1" epub:type="footnote" role="doc-footnote">A note.</aside></section></main></body></html>';
    const patches = patchFirstBlock(source, 'A <em class="term">corrected word</em>.');
    const result = applyContentPatches(source, patches);
    expect(result).toMatch(/^<!DOCTYPE html><html lang="en" xml:lang="en">/i);
    expect(result).toContain('<head><meta charset="utf-8"><title>Book</title><style>.chapter{font-weight:bold}</style></head>');
    expect(result).toContain('<body class="book">');
    expect(result).toContain('<main epub:type="bodymatter">');
    expect(result).toContain('id="fn-1" epub:type="footnote" role="doc-footnote"');
    expect(result).toContain('corrected word');
  });

  it("permits text corrections but rejects rich inline, footnote, and template topology changes", () => {
    const source = '<p id="body">Before <a href="#fn-1" epub:type="noteref" role="doc-noteref">1</a><template data-slot="person">{{name}}</template></p>';
    const valid = patchFirstBlock(source, 'After <a href="#fn-1" epub:type="noteref" role="doc-noteref">1</a><template data-slot="person">{{name}}</template>');
    expect(validateContentPatches(valid)).toBeNull();

    const changedLink = patchFirstBlock(source, 'Before <a href="#fn-2" epub:type="noteref" role="doc-noteref">1</a><template data-slot="person">{{name}}</template>');
    expect(validateContentPatches(changedLink)).toMatch(/attributes|links/i);

    const changedTemplate = patchFirstBlock(source, 'Before <a href="#fn-1" epub:type="noteref" role="doc-noteref">1</a><template data-slot="other">{{name}}</template>');
    expect(validateContentPatches(changedTemplate)).toMatch(/template structure/i);
    expect(() => applyContentPatches(source, changedTemplate)).toThrow(/Only text-node corrections/);
  });
});

describe("removing a stray piece of text", () => {
  it.each([
    ["<p><em>Title</em> 12</p>", "<em>Title</em>", "<p><em>Title</em></p>"],
    ['<p>A<a href="#n">1</a> tail</p>', 'A<a href="#n">1</a>', '<p>A<a href="#n">1</a></p>'],
    ["<p>Kept.</p><p>12</p>", "", "<p>Kept.</p>"],
    ["<p>12</p><p>Kept.</p>", "", "<p>Kept.</p>"],
  ])("accepts %s", (source, html, expected) => {
    const blocks = editableSemanticBlocks(source);
    const index = blocks.findIndex((block) => !block.html.startsWith("Kept"));
    blocks[index] = { ...blocks[index], html };
    const patches = changedContentPatches(source, blocks);
    expect(validateContentPatches(patches)).toBeNull();
    expect(applyContentPatches(source, patches)).toBe(expected);
  });

  it.each([
    ['<p id="target">12</p><p>Kept.</p>', '<p id="target"></p><p>Kept.</p>'],
    ["<ul><li><p>12</p></li><li><p>Kept.</p></li></ul>", "<ul><li><p></p></li><li><p>Kept.</p></li></ul>"],
    ["<figure><p>12</p><p>Kept.</p></figure>", "<figure><p></p><p>Kept.</p></figure>"],
    ["<table><tbody><tr><td>12</td><td>Kept.</td></tr></tbody></table>", "<table><tbody><tr><td></td><td>Kept.</td></tr></tbody></table>"],
  ])("empties but keeps a block whose place matters: %s", (source, expected) => {
    const blocks = editableSemanticBlocks(source);
    expect(blocks[0].removable).toBe(false);
    blocks[0] = { ...blocks[0], html: "" };
    expect(applyContentPatches(source, changedContentPatches(source, blocks))).toBe(expected);
  });

  it("says which emptied paragraphs go, and where the others stand then", () => {
    const source = "<section><p>1</p><p>2</p></section><p>3</p><p>Four</p>";
    const blocks = editableSemanticBlocks(source);
    const originals = new Map(blocks.map((block) => [block.id, block]));
    const emptied = blocks.map((block) => ({ ...block, html: block.html === "Four" ? "4" : "" }));
    const patches = changedContentPatches(source, emptied);
    const removed = removedBlocks(new Map(patches.map((patch, index) => [blocks[index].id, patch])), originals);
    expect(removed.map((block) => block.html)).toEqual(["1", "3"]);
    expect(applyContentPatches(source, patches)).toBe("<section><p></p></section><p>4</p>");
    expect(pathWithout(blocks[3].path, removed)).toEqual([1]);
    expect(pathWithout(blocks[1].path, removed)).toEqual([0, 0]);
  });

  it("finds every block before it removes one", () => {
    const source = "<p>1</p><p>Two</p><p>3</p><p>Four</p>";
    const blocks = editableSemanticBlocks(source).map((block) => ({ ...block, html: { "1": "", "3": "", Two: "2", Four: "4" }[block.html] ?? "" }));
    expect(applyContentPatches(source, changedContentPatches(source, blocks))).toBe("<p>2</p><p>4</p>");
  });

  it("keeps a comment and a space at the beginning of a block", () => {
    const source = "<p><!-- keep --> A</p><p> B</p>";
    const blocks = editableSemanticBlocks(source);
    blocks[0] = { ...blocks[0], html: replaceTextRuns(blocks[0].html, [" a"]) };
    blocks[1] = { ...blocks[1], html: replaceTextRuns(blocks[1].html, [" b"]) };
    expect(blocks.map((block) => block.html)).toEqual(["<!-- keep --> a", " b"]);
    expect(textRuns(" B", " B")).toEqual([{ text: " B", context: "" }]);
    expect(applyContentPatches(source, changedContentPatches(source, blocks))).toBe("<p><!-- keep --> a</p><p> b</p>");
    expect(validateContentPatches(patchFirstBlock(source, "A"))).toContain("changes inline elements");
  });

  it("keeps an emptied paragraph that holds a comment", () => {
    const source = "<p>&nbsp;<!-- keep -->12</p><p>Kept.</p>";
    const blocks = editableSemanticBlocks(source);
    blocks[0] = { ...blocks[0], html: replaceTextRuns(blocks[0].html, [""]) };
    expect(applyContentPatches(source, changedContentPatches(source, blocks))).toBe("<p>&nbsp;<!-- keep --></p><p>Kept.</p>");
  });

  it("still refuses a change of elements", () => {
    expect(validateContentPatches(patchFirstBlock("<p>A <em>b</em></p>", "A b"))).toContain("changes inline elements");
  });

  it("offers an emptied piece of text again", () => {
    const original = "A <em>b</em> c<!-- x --> d";
    expect(textRuns(original, original).map((run) => run.text)).toEqual(["A ", "b", " c", " d"]);
    const edited = replaceTextRuns(original, ["A ", "", "", " <d>"]);
    expect(edited).toBe("A <em></em><!-- x --> &lt;d&gt;");
    expect(textRuns(original, edited)).toEqual([
      { text: "A ", context: "" }, { text: "", context: "Italic text" }, { text: "", context: "" }, { text: " <d>", context: "" },
    ]);
    expect(replaceTextRuns(original, ["A ", "b", " c", " d"])).toBe(original);
  });
});

it("finds a corrected block beside a drawn diagram", () => {
  const preview = document.createElement("div");
  preview.innerHTML = '<p>Before</p><figure class="diagram-rendered-v1"><figcaption>Caption</figcaption><img alt=""><p>Description</p></figure><p>After</p>';
  const figure = preview.querySelector("figure");
  // The source holds the template, the labels and then the caption.
  expect(findBlockInPreview(preview, [1, 2], "figcaption")).toBe(figure?.querySelector("figcaption"));
  expect(findBlockInPreview(preview, [1, 1, 0], "p")).toBe(figure);
  expect(findBlockInPreview(preview, [2], "p")?.textContent).toBe("After");
  expect(findBlockInPreview(preview, [3], "p")).toBeNull();
  preview.querySelector("figure")?.removeAttribute("class");
  expect(findBlockInPreview(preview, [1, 2], "p")?.textContent).toBe("Description");
});
