import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/svelte";
import { createClassComponent } from "svelte/legacy";
import { afterEach, describe, expect, it, vi } from "vitest";
import TargetBlockCandidateEditor from "./TargetBlockCandidateEditor.svelte";

const candidate = {
  contract_version: "translation-block-editor-v1",
  content: "Hello <em>world</em><lit r=\"1\">AXIOM-7319</lit><br/>",
  fields: [{ name: "alt", value: "alt text" }]
};

const source = {
  editor: {
    contract_version: "translation-block-editor-v1",
    content: "Hello <em>world</em><lit r=\"1\">AXIOM-7319</lit><br/>",
    fields: [{ name: "alt", value: "Old description" }]
  }
};

const opened = [];

afterEach(() => {
  cleanup();
  for (const close of opened.splice(0)) close();
});

describe("TargetBlockCandidateEditor", () => {
  it("edits one formatted translation surface without exposing scaffolding", async () => {
    const onChange = vi.fn();
    const view = render(TargetBlockCandidateEditor, { props: { candidate, source, onChange } });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.textContent).toContain("AXIOM-7319"));

    expect(editor.querySelector("em").textContent).toBe("world");
    expect(editor.querySelector("lit").getAttribute("contenteditable")).toBe("false");
    expect(view.container.querySelector(".protected-chip")).toBeNull();
    expect(view.container.querySelector(".literal-chip")).toBeNull();
    expect(view.container.textContent).not.toContain("line break");
    expect(view.container.textContent).not.toContain("token");

    editor.innerHTML = "Cześć <em>świecie</em><lit r=\"1\">AXIOM-7319</lit><br>";
    await fireEvent.input(editor);
    expect(onChange.mock.calls.at(-1)[0]).toEqual({
      ...candidate,
      content: "Cześć <em>świecie</em><lit r=\"1\">AXIOM-7319</lit><br/>"
    });

    const lexical = view.getByRole("textbox", { name: "Translated alt" });
    await fireEvent.input(lexical, { target: { value: "Nowy tekst alternatywny" } });
    expect(onChange.mock.calls.at(-1)[0].fields).toEqual([
      { name: "alt", value: "Nowy tekst alternatywny" }
    ]);
  });

  it("undoes edits that remove source formatting or fixed text", async () => {
    const onChange = vi.fn();
    const view = render(TargetBlockCandidateEditor, { props: { candidate, source, onChange } });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.querySelector("em")).toBeTruthy());

    editor.innerHTML = "Cześć bez struktury";
    await fireEvent.input(editor);

    expect(onChange).not.toHaveBeenCalled();
    expect(editor.querySelector("em").textContent).toBe("world");
    expect(editor.querySelector("lit").textContent).toBe("AXIOM-7319");
    expect(view.getByRole("status").textContent).toContain("removed");
  });

  // The workspace hands every change back to the editor in the same step.
  async function open(content) {
    const editor = { ...candidate, content, fields: [] };
    const target = document.body.appendChild(document.createElement("div"));
    const changes = [];
    const component = createClassComponent({
      component: TargetBlockCandidateEditor,
      target,
      props: {
        candidate: editor,
        source: { editor },
        onChange: (next) => {
          changes.push(next.content);
          component.$set({ candidate: next });
        }
      }
    });
    const surface = within(target).getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(surface.childNodes.length).toBeGreaterThan(0));
    opened.push(() => {
      component.$destroy();
      target.remove();
    });
    return { view: within(target), surface, content: () => changes.at(-1) };
  }

  function select(start, end) {
    const range = document.createRange();
    range.setStart(...start);
    range.setEnd(...end);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  it("keeps a link and lets it take new words when its own are deleted", async () => {
    const { view, surface, content } = await open("Ein <a r=\"1\">alter</a> Satz.");
    const word = surface.querySelector("a").firstChild;
    select([word, 0], [word, 5]);
    const deletion = { inputType: "deleteContentBackward", cancelable: true };
    expect(await fireEvent(surface, new InputEvent("beforeinput", deletion))).toBe(false);
    expect(content()).toBe("Ein <a r=\"1\"></a> Satz.");
    expect((await view.findByRole("status")).textContent).toContain("link has no text");

    // The cursor is still in the link, where the browser puts the next letter.
    const { startContainer, startOffset } = window.getSelection().getRangeAt(0);
    expect(startContainer.parentElement.localName).toBe("a");
    startContainer.insertData(startOffset, "neuer");
    await fireEvent.input(surface);
    expect(content()).toBe("Ein <a r=\"1\">neuer</a> Satz.");
    expect(view.queryByRole("status")).toBeNull();
  });

  it("puts new words into an empty link that is selected", async () => {
    const { surface, content } = await open("Ein <a r=\"1\">alter</a> Satz.");
    const link = surface.querySelector("a");
    const deletion = { inputType: "deleteContentBackward", cancelable: true };
    const typing = { inputType: "insertText", data: "Neu", cancelable: true };
    const empty = async () => {
      select([link, 0], [link, link.childNodes.length]);
      await fireEvent(surface, new InputEvent("beforeinput", deletion));
      expect(content()).toBe("Ein <a r=\"1\"></a> Satz.");
    };
    await empty();
    select([link.firstChild, 0], [link.firstChild, link.firstChild.length]);
    await fireEvent(surface, new InputEvent("beforeinput", typing));
    expect(content()).toBe("Ein <a r=\"1\">Neu</a> Satz.");

    // The selection may go on into the text after the link.
    await empty();
    select([link.firstChild, 0], [link.nextSibling, 5]);
    await fireEvent(surface, new InputEvent("beforeinput", typing));
    expect(content()).toBe("Ein <a r=\"1\">Neu</a>.");
  });

  it("keeps an invisible character that belongs to the fixed text", async () => {
    const { surface, content } = await open("Satz <lit r=\"1\">A\ufeffB</lit>");
    surface.firstChild.data = "Text ";
    await fireEvent.input(surface);
    expect(content()).toBe("Text <lit r=\"1\">A\ufeffB</lit>");
  });

  it("replaces a whole sentence around its fixed text", async () => {
    const { surface, content } = await open("Ein <em>alter</em><lit r=\"1\">3</lit> Satz.");
    select([surface, 0], [surface, surface.childNodes.length]);
    const typing = { inputType: "insertText", data: "N", cancelable: true };
    await fireEvent(surface, new InputEvent("beforeinput", typing));
    expect(content()).toBe("N<em></em><lit r=\"1\">3</lit>");
  });

  it("does not delete fixed text", async () => {
    const { view, surface, content } = await open("Satz<lit r=\"1\">3</lit>");
    select([surface, 1], [surface, 2]);
    const deletion = { inputType: "deleteContentBackward", cancelable: true };
    expect(await fireEvent(surface, new InputEvent("beforeinput", deletion))).toBe(false);
    expect(content()).toBeUndefined();
    expect(surface.querySelector("lit").textContent).toBe("3");
    expect((await view.findByRole("status")).textContent).toContain("stays where it is");
  });

  it("ignores the line break that browsers leave in an emptied text", async () => {
    const { surface, content } = await open("Ein Satz.");
    surface.innerHTML = "<br>";
    await fireEvent.input(surface);
    expect(content()).toBe("");
    surface.textContent = "Neu";
    await fireEvent.input(surface);
    expect(content()).toBe("Neu");
  });

  it("returns the cursor when an edit has to be undone", async () => {
    const { surface } = await open("Ein alter Satz<lit r=\"1\">3</lit>");
    select([surface.firstChild, 4], [surface.firstChild, 4]);
    await fireEvent(surface, new InputEvent("beforeinput", { inputType: "insertFromDrop" }));
    surface.textContent = "ohne festen Text";
    await fireEvent.input(surface);
    expect(surface.textContent).toBe("Ein alter Satz3");
    expect(window.getSelection().getRangeAt(0).startOffset).toBe(4);
  });

  it("returns the cursor to the same letter after words were replaced", async () => {
    const { surface } = await open("A <em>B</em> tail<lit r=\"1\">3</lit>");
    const word = surface.querySelector("em").firstChild;
    select([word, 0], [word, 1]);
    const typing = { inputType: "insertText", data: "X", cancelable: true };
    await fireEvent(surface, new InputEvent("beforeinput", typing));
    const tail = surface.querySelector("em").nextSibling;
    select([tail, 1], [tail, 1]);
    await fireEvent(surface, new InputEvent("beforeinput", { inputType: "insertFromDrop" }));
    surface.querySelector("lit").remove();
    await fireEvent.input(surface);
    expect(surface.textContent).toBe("A X tail3");
    const { startContainer, startOffset } = window.getSelection().getRangeAt(0);
    expect([startContainer.data, startOffset]).toEqual([" tail", 1]);
  });

  it("keeps the selection when a format cannot be taken away", async () => {
    const { surface } = await open("A <em>B</em> tail<lit r=\"1\">3</lit>");
    select([surface.firstChild, 0], [surface.firstChild, 1]);
    await fireEvent(surface, new InputEvent("beforeinput", { inputType: "insertFromDrop" }));
    const word = surface.querySelector("em").firstChild;
    select([word, 0], [word, 1]);
    await fireEvent.keyDown(surface, { key: "i", ctrlKey: true });
    expect(surface.querySelector("em").textContent).toBe("B");
    expect(window.getSelection().toString()).toBe("B");
  });

  it("keeps the selection next to a fixed text", async () => {
    const { surface } = await open("A<lit r=\"1\">3</lit><em>B</em>");
    const word = surface.querySelector("em").firstChild;
    select([word, 0], [word, 1]);
    await fireEvent.keyDown(surface, { key: "i", ctrlKey: true });
    const range = window.getSelection().getRangeAt(0);
    expect(range.toString()).toBe("B");
    expect(range.startContainer.parentElement.localName).toBe("em");
  });

  it("does not count the place of an empty element as part of a note's words", async () => {
    const onAddNote = vi.fn();
    const words = ["x".repeat(80), "y".repeat(80)];
    const editor = { ...candidate, content: words.join("<em></em>"), fields: [] };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: editor, source: { editor }, canAnnotate: true, onAddNote }
    });
    const surface = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(surface.querySelector("em")).toBeTruthy());
    select([surface, 0], [surface, surface.childNodes.length]);
    await fireEvent.mouseUp(surface);
    const add = view.getByRole("button", { name: "Add note to selected translation" });
    expect(add.disabled).toBe(false);
    await fireEvent.click(add);
    expect(onAddNote).toHaveBeenCalledWith({ kind: "target", text: words.join(""), occurrence_index: 0 });
  });

  it("adds target-only emphasis with the standard keyboard shortcuts", async () => {
    const onChange = vi.fn();
    const plainCandidate = { ...candidate, content: "Hello world" };
    const plainSource = {
      editor: { ...source.editor, content: "Hello world" }
    };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: plainCandidate, source: plainSource, onChange }
    });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.textContent).toBe("Hello world"));
    const range = document.createRange();
    range.setStart(editor.firstChild, 0);
    range.setEnd(editor.firstChild, 5);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);

    await fireEvent.keyDown(editor, { key: "b", ctrlKey: true });

    expect(onChange.mock.calls.at(-1)[0].content).toBe(
      "<strong>Hello</strong> world"
    );
  });

  it("offers only the target-safe inline formats when text is selected", async () => {
    const onChange = vi.fn();
    const plainCandidate = { ...candidate, content: "Hello world", fields: [] };
    const plainSource = {
      editor: { ...source.editor, content: "Hello world", fields: [] }
    };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: plainCandidate, source: plainSource, onChange }
    });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.textContent).toBe("Hello world"));
    const range = document.createRange();
    range.setStart(editor.firstChild, 0);
    range.setEnd(editor.firstChild, 5);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);

    await fireEvent.mouseUp(editor);

    expect(view.getByRole("button", { name: "Bold selected text" })).toBeTruthy();
    expect(view.getByRole("button", { name: "Italicize selected text" })).toBeTruthy();
    expect(view.getByRole("button", { name: "Underline selected text" })).toBeTruthy();
    expect(view.getByRole("button", { name: "Superscript selected text" })).toBeTruthy();
    expect(view.getByRole("button", { name: "Subscript selected text" })).toBeTruthy();

    await fireEvent.click(view.getByRole("button", { name: "Superscript selected text" }));
    expect(onChange.mock.calls.at(-1)[0].content).toBe("<sup>Hello</sup> world");
  });

  it("offers an annotation action for selected fixed text without offering unsafe formatting", async () => {
    const onAddNote = vi.fn();
    const fixedCandidate = { ...candidate, content: '<lit r="1">א</lit> Heading', fields: [] };
    const fixedSource = {
      editor: { ...source.editor, content: fixedCandidate.content, fields: [] }
    };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: fixedCandidate, source: fixedSource, canAnnotate: true, onAddNote }
    });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.querySelector("lit")?.textContent).toBe("א"));
    const range = document.createRange();
    range.selectNodeContents(editor.querySelector("lit"));
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);

    await fireEvent.mouseUp(editor);

    expect(view.queryByRole("button", { name: "Bold selected text" })).toBeNull();
    await fireEvent.click(view.getByRole("button", { name: "Add note to selected translation" }));
    expect(onAddNote).toHaveBeenCalledWith({
      kind: "target",
      text: "א",
      occurrence_index: 0
    });
  });

  it("keeps boundary-only source literals canonical but visually ignorable", async () => {
    const onChange = vi.fn();
    const boundaryCandidate = {
      ...candidate,
      content: '<lit r="1">\n</lit><span r="2">TENKO SAN</span><lit r="3">\n</lit>',
      fields: []
    };
    const boundarySource = {
      editor: {
        ...source.editor,
        content: boundaryCandidate.content,
        fields: []
      }
    };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: boundaryCandidate, source: boundarySource, onChange }
    });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.textContent).toContain("TENKO SAN"));

    expect(editor.querySelector('lit[data-boundary-whitespace="leading"]')).toBeTruthy();
    expect(editor.querySelector('lit[data-boundary-whitespace="trailing"]')).toBeTruthy();

    editor.querySelector("span").textContent = "TENKO";
    await fireEvent.input(editor);
    expect(onChange).toHaveBeenCalledWith({
      ...boundaryCandidate,
      content: '<lit r="1">\n</lit><span r="2">TENKO</span><lit r="3">\n</lit>'
    });
  });

  it("drops the line feed of a browser but keeps one that the source has", async () => {
    for (const [sourceText, kept] of [["Hello", "Cześć"], ["Hello\n", "Cześć\n"]]) {
      const onChange = vi.fn();
      const view = render(TargetBlockCandidateEditor, {
        props: {
          candidate: { ...candidate, content: sourceText, fields: [] },
          source: { editor: { ...source.editor, content: sourceText, fields: [] } },
          onChange
        }
      });
      const editor = view.getByRole("textbox", { name: "Translation text" });
      await waitFor(() => expect(editor.textContent).toContain("Hello"));
      editor.textContent = "Cześć\n";
      await fireEvent.input(editor);
      expect(onChange.mock.calls.at(-1)[0].content).toBe(kept);
      view.unmount();
    }
  });

  it("presents a lone translated alt value as ordinary editorial text", () => {
    const altCandidate = { ...candidate, content: "", fields: [{ name: "alt", value: "Portret" }] };
    const altSource = {
      editor: { ...source.editor, content: "", fields: [{ name: "alt", value: "Portrait" }] }
    };
    const view = render(TargetBlockCandidateEditor, {
      props: { candidate: altCandidate, source: altSource }
    });

    expect(view.getByRole("textbox", { name: "Translated alt" }).value).toBe("Portret");
    expect(view.container.querySelector("fieldset")).toBeNull();
    expect(view.container.textContent).not.toContain("Accessible text");
  });

  it("is read-only in shared mode", async () => {
    const onChange = vi.fn();
    const view = render(TargetBlockCandidateEditor, { props: { candidate, source, guestMode: true, onChange } });
    const editor = view.getByRole("textbox", { name: "Translation text" });
    await waitFor(() => expect(editor.textContent).toContain("Hello"));
    expect(view.container.querySelector(".candidate-editor").dataset.guestMode).toBe("true");
    expect(editor.getAttribute("contenteditable")).toBe("false");
    expect(view.container.querySelector('button[type="button"]')).toBeNull();
    editor.textContent = "ignored";
    await fireEvent.input(editor);
    expect(onChange).not.toHaveBeenCalled();
  });
});
