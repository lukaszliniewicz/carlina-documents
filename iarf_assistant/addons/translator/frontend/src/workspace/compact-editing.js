import { missingElementAllowance } from "./compact-editor.js";

// Browsers remove a link or an italic word together with its last letter. This
// invisible character holds the place open, and is never part of the text. It
// stands on both sides of the cursor, which browsers otherwise move outside.
const HELD = "\ufeff";
const HELD_PLACE = HELD + HELD;

const FIXED = "lit, br, wbr";

const isHeldPlace = (node) => node.length > 0 && !withoutHeldPlaces(node.data);

export function withoutHeldPlaces(text) {
  return String(text || "").replaceAll(HELD, "");
}

/** Let the cursor enter formatting that has no text at the moment. */
export function holdEmptyElements(root) {
  for (const element of root.querySelectorAll("*")) {
    if (!element.matches(FIXED) && !element.textContent && !element.querySelector(FIXED)) {
      element.append(HELD_PLACE);
    }
  }
}

function textNodes(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) {
    if (!walker.currentNode.parentElement.closest("lit")) nodes.push(walker.currentNode);
  }
  return nodes;
}

/** The parts of editable text nodes that lie in a range. */
function textPieces(root, range) {
  return textNodes(root).flatMap((node) => {
    if (!range.intersectsNode(node)) return [];
    const start = node === range.startContainer ? range.startOffset : 0;
    const end = node === range.endContainer ? range.endOffset : node.length;
    return start < end ? [{ node, start, end }] : [];
  });
}

function covered(element, pieces) {
  const inside = textNodes(element).filter((node) => node.length);
  return inside.length > 0 && inside.every((node) => pieces.some((piece) => (
    piece.node === node && piece.start === 0 && piece.end === node.length
  )));
}

/** The source elements that the browser would remove with the text in a range. */
function elementsAtRisk(root, pieces, sourceContent) {
  const allowance = missingElementAllowance(root, sourceContent);
  return [...root.querySelectorAll("*")].filter((element) => {
    if (element.matches(FIXED) || element.querySelector(FIXED) || !covered(element, pieces)) return false;
    const key = `${element.localName}:${element.getAttribute("r") || ""}`;
    const spare = allowance.get(key) || 0;
    if (spare > 0) allowance.set(key, spare - 1);
    return spare <= 0;
  });
}

function containsFixed(root, range) {
  return [...root.querySelectorAll(FIXED)].some((node) => range.intersectsNode(node));
}

/** Say whether the browser may make this change by itself. */
export function editNeedsCare(root, range, sourceContent) {
  return !range.collapsed
    && (containsFixed(root, range) || elementsAtRisk(root, textPieces(root, range), sourceContent).length > 0);
}

function select(node, start, end = start) {
  const range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, end);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
}

function replacePiece({ node, start, end }, text) {
  select(node, start, end);
  // The browser's own command keeps its undo working.
  const done = text
    ? document.execCommand?.("insertText", false, text)
    : document.execCommand?.("delete");
  if (done) return;
  node.replaceData(start, end - start, text);
  select(node, start + text.length);
}

/**
 * Replace the words in a range, and keep the links, formatting and fixed text in it.
 * New words go where the range begins, also into a link that is empty at the moment.
 * Returns false when the range holds no place for words.
 */
export function replaceWords(root, range, text, sourceContent) {
  const pieces = textPieces(root, range);
  const words = pieces.flatMap(({ node, start, end }) => (
    [...node.data.slice(start, end).matchAll(/[^\ufeff]+/g)].map((word) => ({
      node,
      start: start + word.index,
      end: start + word.index + word[0].length
    }))
  ));
  if (text && pieces.length && isHeldPlace(pieces[0].node)) {
    words.unshift({ node: pieces[0].node, start: 1, end: 1 });
  }
  if (!words.length) return false;
  const [first, ...rest] = words;
  const atRisk = elementsAtRisk(root, pieces, sourceContent);
  const places = new Set([first.node]);
  for (const element of atRisk) {
    if (!atRisk.some((other) => other !== element && element.contains(other))) {
      places.add(textNodes(element).filter((node) => node.length).at(-1));
    }
  }
  for (const node of places) {
    if (!node.data.includes(HELD)) node.appendData(HELD_PLACE);
  }
  for (const piece of rest.reverse()) replacePiece(piece, "");
  replacePiece(first, text);
  if (first.node.data === HELD_PLACE) select(first.node, 1);
  return true;
}

/** How many characters of the text lie before a position. */
function offsetOf(root, node, offset) {
  const before = document.createRange();
  before.selectNodeContents(root);
  before.setEnd(node, offset);
  return withoutHeldPlaces(before.toString()).length;
}

/** The place in a text node after so many characters of the text. */
function placeIn(node, count) {
  let place = 0;
  for (let left = count; left > 0; place += 1) {
    if (node.data[place] !== HELD) left -= 1;
  }
  return place;
}

export function selectionOffsets(root) {
  const selection = window.getSelection();
  if (!selection?.rangeCount) return null;
  const range = selection.getRangeAt(0);
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return null;
  return [
    offsetOf(root, range.startContainer, range.startOffset),
    offsetOf(root, range.endContainer, range.endOffset)
  ];
}

export function restoreSelection(root, offsets) {
  if (!offsets) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  range.selectNodeContents(root);
  range.collapse(false);
  let passed = 0;
  let started = false;
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const { length } = withoutHeldPlaces(node.data);
    // At the end of a fixed text, the place belongs to what follows.
    const left = offsets[0] - passed;
    if (!started && (left < length || (left === length && !node.parentElement.closest("lit")))) {
      range.setStart(node, placeIn(node, left));
      started = true;
    }
    if (started && offsets[1] <= passed + length) {
      range.setEnd(node, placeIn(node, offsets[1] - passed));
      break;
    }
    passed += length;
  }
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
}
