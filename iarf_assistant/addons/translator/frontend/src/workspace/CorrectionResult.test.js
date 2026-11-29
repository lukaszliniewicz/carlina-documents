import { cleanup, fireEvent, render } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import CorrectionResult from "./CorrectionResult.svelte";

afterEach(cleanup);

const counts = {
  targets: 40,
  translator_notes: 2,
  glossary_concepts: 4,
  glossary_relocked: 2,
  reader_notes: 3,
  flags: 1,
  shared_glossary_binding: null
};

describe("CorrectionResult", () => {
  it("explains a joined merge and what carried", () => {
    const view = render(CorrectionResult, {
      props: {
        result: {
          action: "merge_next",
          blockOrder: 12,
          carried: {
            counts,
            merged_target: { state: "joined", reason: "joined" },
            reanchored_reader_notes: [],
            not_carried: []
          }
        }
      }
    });
    expect(view.getByText("Blocks 12 and 13 are now block 12.")).toBeTruthy();
    expect(view.getByText(/translations were joined/)).toBeTruthy();
    expect(
      view.getByText("Carried over: 3 reader notes, 1 flag and 4 glossary terms (2 locked again).")
    ).toBeTruthy();
    expect(view.queryByText(/earlier structure/)).toBeNull();
  });

  it("says why a merged block is translated again", () => {
    const view = render(CorrectionResult, {
      props: {
        result: {
          action: "merge_previous",
          blockOrder: 8,
          carried: {
            counts: { ...counts, reader_notes: 0, flags: 0, glossary_concepts: 0 },
            merged_target: { state: "retranslate", reason: "mid_sentence" },
            reanchored_reader_notes: [],
            not_carried: []
          }
        }
      }
    });
    expect(view.getByText("Blocks 7 and 8 are now block 7.")).toBeTruthy();
    expect(view.getByText(/ended mid-sentence/)).toBeTruthy();
    expect(view.queryByText(/Carried over/)).toBeNull();
  });

  it("lists re-anchored notes with navigation and what an exclusion left behind", async () => {
    const onNavigate = vi.fn();
    const view = render(CorrectionResult, {
      props: {
        onNavigate,
        result: {
          action: "exclude",
          blockOrder: 14,
          carried: {
            counts,
            reanchored_reader_notes: [
              { predecessor_note_id: "n1", successor_note_id: "n2", block_id: "b-12", block_order: 12, excerpt: "Compare the 1921 edition." }
            ],
            not_carried: [
              { kind: "reader_note", predecessor_id: "n9", reason: "block-excluded", block_order: 14, excerpt: "Running head" },
              { kind: "flag", predecessor_id: "f3", reason: "block-excluded", block_order: 14, excerpt: "Page number in text", flag_kind: "source_defect", state: "open" }
            ],
            not_carried_total: 53
          }
        }
      }
    });
    expect(view.getByText("Block 14 is excluded from translation.")).toBeTruthy();
    expect(view.getByText("Block 12: “Compare the 1921 edition.”")).toBeTruthy();
    await fireEvent.click(view.getByRole("button", { name: "Show" }));
    expect(onNavigate).toHaveBeenCalledWith({ block_id: "b-12", order: 12 });
    expect(view.getByText("Reader note on block 14: “Running head”")).toBeTruthy();
    expect(view.getByText("Source problem flag on block 14, open: “Page number in text”")).toBeTruthy();
    expect(view.getByText("and 51 more.")).toBeTruthy();
  });

  it("names records it can no longer read without inventing a block", () => {
    const view = render(CorrectionResult, {
      props: {
        result: {
          action: "exclude",
          blockOrder: 3,
          carried: {
            counts,
            reanchored_reader_notes: [{ predecessor_note_id: "n1", successor_note_id: "n2" }],
            not_carried: [
              { kind: "flag", predecessor_id: "f1", reason: "block-excluded" },
              { kind: "reader_note", predecessor_id: "n5", reason: "block-excluded", block_order: null }
            ],
            not_carried_total: 2
          }
        }
      }
    });
    expect(view.getByText("Flag")).toBeTruthy();
    expect(view.getAllByText("Reader note")).toHaveLength(2);
    expect(view.queryByText(/undefined|null/)).toBeNull();
    expect(view.queryByRole("button", { name: "Show" })).toBeNull();
  });

  it("can be dismissed", async () => {
    const onDismiss = vi.fn();
    const view = render(CorrectionResult, {
      props: { onDismiss, result: { action: "exclude", blockOrder: 1, carried: null } }
    });
    await fireEvent.click(view.getByRole("button", { name: "Dismiss this summary" }));
    expect(onDismiss).toHaveBeenCalled();
  });
});
