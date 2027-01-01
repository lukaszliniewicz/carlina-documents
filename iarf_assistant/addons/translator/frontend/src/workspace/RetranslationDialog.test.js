import { cleanup, fireEvent, render, waitFor } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import RetranslationDialog from "./RetranslationDialog.svelte";

afterEach(cleanup);

describe("RetranslationDialog", () => {
  it("offers only saved dossiers covering every selected block", async () => {
    const onSubmit = vi.fn();
    const view = render(RetranslationDialog, {
      props: {
        open: true,
        selectionCount: 2,
        selectedBlockIds: ["block-2", "block-4"],
        accessRole: "owner",
        dossiers: [
          {
            dossier_id: "narrow-dossier",
            revision_id: "narrow-revision",
            version: 1,
            scope: { kind: "blocks", block_ids: ["block-2"] }
          },
          {
            dossier_id: "covering-dossier",
            revision_id: "covering-revision",
            version: 3,
            scope: { kind: "blocks", block_ids: ["block-2", "block-4"] },
            conclusion_provenance: "external_unverified"
          }
        ],
        onSubmit
      }
    });

    const dossierSelect = view.getByRole("combobox", { name: /dossier revision/i });
    expect([...dossierSelect.options].map((option) => option.value)).toEqual([
      "covering-revision"
    ]);

    await fireEvent.submit(view.container.querySelector("form"));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      research_choice: "reuse_dossier",
      dossier_revision_id: "covering-revision",
      execute_now: true
    });
  });

  it("starts afresh each time it opens", async () => {
    const onSubmit = vi.fn();
    const view = render(RetranslationDialog, {
      props: { open: false, selectionCount: 1, selectedBlockIds: ["block-1"], accessRole: "owner", defaultAnnotationProfile: "study", dossiers: [], onSubmit }
    });
    await view.rerender({ open: true });
    await fireEvent.input(view.container.querySelector("textarea"), { target: { value: "For the last selection only" } });
    await view.rerender({ open: false });
    await view.rerender({ open: true });
    await fireEvent.submit(view.container.querySelector("form"));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      custom_prompt: null, rationale: null, annotation_profile: "study", research_choice: "await_external", execute_now: false
    });
  });

  it("only records the request while no model is chosen", async () => {
    const onSubmit = vi.fn();
    const view = render(RetranslationDialog, {
      props: {
        open: true, selectionCount: 1, selectedBlockIds: ["block-1"], accessRole: "owner", modelChosen: false, onSubmit,
        dossiers: [{ dossier_id: "dossier-1", revision_id: "revision-1", version: 1, scope: { kind: "document" } }]
      }
    });
    const research = view.getByRole("combobox", { name: /research context/i });
    expect([...research.options].find((option) => option.value === "fresh_document").disabled).toBe(true);
    expect(view.getByRole("option", { name: "Let the agent do its own research" })).toBeTruthy();
    await fireEvent.click(view.getByRole("button", { name: "Record request" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ research_choice: "reuse_dossier", execute_now: false });
  });
});
