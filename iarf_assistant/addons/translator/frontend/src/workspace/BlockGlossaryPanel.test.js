import { cleanup, fireEvent, render } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import BlockGlossaryPanel from "./BlockGlossaryPanel.svelte";
afterEach(cleanup);

describe("BlockGlossaryPanel", () => {
  it("opens the exact locked term selected from shared update review", async () => {
    const view = render(BlockGlossaryPanel, { props: {
      loaded: true, accessRole: "owner", focusConceptId: "locked-community",
      entries: [{ concept_id: "locked-community", active_version: 2, source_term: "community", target_term: "wspólnota", notes: "Local choice" }]
    } });
    expect((await view.findByRole("textbox", { name: "Source term" })).value).toBe("community");
  });
  it("edits accepted contextual target variants as one rendering per line", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    const entry = {
      concept_id: "concept-1",
      active_version: 1,
      source_term: "freireligiös",
      target_term: "free-religious",
      notes: "Historical movement",
      scope: "document",
      updated_at: null,
      usage: {
        sense: "",
        match_policy: "preferred",
        source_forms: ["freireligiös"],
        accepted_target_forms: ["Free Religious"],
        observations: [],
        provenance: "human-owner"
      }
    };
    const view = render(BlockGlossaryPanel, {
      props: {
        entries: [entry],
        proposals: [],
        suggestions: [],
        loaded: true,
        accessRole: "owner",
        onSave
      }
    });

    expect(view.getByText("Accepted target variants: Free Religious")).toBeTruthy();
    await fireEvent.click(view.getByRole("button", { name: "Edit" }));

    const variants = view.getByRole("textbox", {
      name: /Accepted contextual variants/
    });
    expect(variants.value).toBe("Free Religious");
    await fireEvent.input(variants, {
      target: { value: "Free Religious\nFree-Religious Society" }
    });
    await fireEvent.click(view.getByRole("button", { name: "Save term" }));

    expect(onSave).toHaveBeenCalledOnce();
    expect(onSave.mock.calls[0][0]).toEqual(expect.objectContaining({
      concept_id: "concept-1",
      source_term: "freireligiös",
      target_term: "free-religious",
      accepted_target_forms: ["Free Religious", "Free-Religious Society"]
    }));
  });

  it("classifies terms, filters unverified ones and saves kind and verification", async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    const usage = (kind, verification) => ({ sense: "", match_policy: "preferred", source_forms: ["x"], observations: [], provenance: "human-owner", kind, verification });
    const entries = [
      { concept_id: "c-1", active_version: 1, source_term: "Allgemeine Zeitung", target_term: "Allgemeine Zeitung", notes: null, scope: "document", updated_at: null, usage: usage("do_not_translate", "verified") },
      { concept_id: "c-2", active_version: 1, source_term: "Gemeinde", target_term: "parish", notes: null, scope: "document", updated_at: null, usage: usage("term", "unverified") }
    ];
    const view = render(BlockGlossaryPanel, { props: { entries, proposals: [], suggestions: [], loaded: true, accessRole: "owner", onSave } });

    expect(view.getByText("Do not translate · Verified")).toBeTruthy();
    expect(view.getByText("Unverified")).toBeTruthy();
    await fireEvent.click(view.getByLabelText("Show only unverified entries (1)"));
    expect(view.queryByText("Do not translate · Verified")).toBeNull();

    await fireEvent.click(view.getByRole("button", { name: "Edit" }));
    expect(view.getByLabelText("Verification").value).toBe("unverified");
    await fireEvent.change(view.getByLabelText("Kind"), { target: { value: "do_not_translate" } });
    expect(view.getByText(/uses the source term as its translation/)).toBeTruthy();
    expect(view.getByRole("button", { name: "Save term" }).disabled).toBe(true);
    await fireEvent.change(view.getByLabelText("Kind"), { target: { value: "name" } });
    await fireEvent.change(view.getByLabelText("Verification"), { target: { value: "verified" } });
    await fireEvent.click(view.getByRole("button", { name: "Save term" }));
    expect(onSave.mock.calls[0][0]).toEqual(expect.objectContaining({ concept_id: "c-2", kind: "name", verification: "verified" }));
  });

  describe("approving a suggestion for a term that is already there", () => {
    const usage = { sense: "religious", match_policy: "exact", source_forms: ["Gemeinde"], accepted_target_forms: ["congregations"], observations: [], provenance: "agent", kind: "name", verification: "verified" };
    const proposal = { proposal_id: "p-1", concept_id: "c-1", source_term: "Gemeinde", target_term: "congregation", notes: "As in the charter.", scope: "document", proposed_at: null, usage };
    const open = async (target_term, proposals = [proposal], source_term = "gemeinde") => {
      const onResolveSuggestion = vi.fn().mockResolvedValue(true);
      const suggestion = { id: "s-1", version: 1, source_term, target_term, notes: "Seen in chapter 2.", state: "pending", created_at: "", author: { type: "external", label: "Research" } };
      const view = render(BlockGlossaryPanel, { props: { entries: [], proposals, suggestions: [suggestion], loaded: true, accessRole: "owner", onResolveSuggestion } });
      await fireEvent.click(view.getAllByRole("button", { name: "Review" })[0]);
      const approve = view.getByRole("button", { name: "Approve term" });
      return { view, approve, sent: () => onResolveSuggestion.mock.calls[0][2] };
    };

    it("keeps the entry with the same translation and what it says", async () => {
      const { view, approve, sent } = await open("congregation");
      expect(view.getByRole("radio", { name: "Keep congregation (religious)" }).checked).toBe(true);
      expect(view.getByLabelText("Verification").value).toBe("verified");
      await fireEvent.click(approve);
      expect(sent()).toEqual(expect.objectContaining({ concept_id: "c-1", kind: "name", verification: "verified", accepted_target_forms: ["congregations"], notes: "As in the charter.\nSeen in chapter 2." }));
      expect(view.getByRole("status").textContent.trim()).toBe("0 locked · 2 suggested");
      expect(sent()).not.toHaveProperty("sense");
    });

    it("waits for a choice before it replaces another translation", async () => {
      const { view, approve, sent } = await open("municipality");
      expect(approve.disabled).toBe(true);
      await fireEvent.click(view.getByRole("radio", { name: "Replace congregation (religious)" }));
      expect(approve.disabled).toBe(false);
      await fireEvent.click(approve);
      expect(sent()).toEqual(expect.objectContaining({ concept_id: "c-1", target_term: "municipality", expected_active_version: 0, expected_proposal_id: "p-1" }));
    });

    it("calls another spelling of the translation a replacement", async () => {
      const { view, approve, sent } = await open("Congregation");
      expect(view.getByRole("radio", { name: "Replace congregation (religious)" }).checked).toBe(true);
      await fireEvent.click(approve);
      expect(sent()).toEqual(expect.objectContaining({ concept_id: "c-1", target_term: "Congregation" }));
    });

    it("finds the term in the same spellings as the server", async () => {
      for (const [entry, suggested] of [["Straße", "STRASSE"], ["ΟΔΟΣ", "οδος"], ["ﬁn", "FIN"], ["\u017fein", "sein"], ["\u03d0\u03af\u03bf\u03c2", "\u03b2\u03af\u03bf\u03c3"]]) {
        const { view } = await open("road", [{ ...proposal, source_term: entry }], suggested);
        expect(view.getByRole("radio", { name: "Replace congregation (religious)" })).toBeTruthy();
        view.unmount();
      }
      const { view } = await open("road", [{ ...proposal, source_term: "ısı" }], "isi");
      expect(view.queryByRole("radio")).toBeNull();
    });

    it("offers an entry that appears while the form is open", async () => {
      const { view, approve } = await open("municipality", []);
      expect(view.queryByRole("radio")).toBeNull();
      await view.rerender({ entries: [{ ...proposal, proposal_id: undefined, active_version: 1 }] });
      expect(view.getByRole("radio", { name: "Replace congregation (religious)" })).toBeTruthy();
      expect(approve.disabled).toBe(true);
    });

    it("asks again when the chosen entry changed meanwhile", async () => {
      const { view, approve } = await open("municipality");
      await fireEvent.click(view.getByRole("radio", { name: "Replace congregation (religious)" }));
      await view.rerender({ proposals: [{ ...proposal, proposal_id: "p-2", target_term: "parish" }] });
      expect(view.getByRole("radio", { name: "Replace parish (religious)" }).checked).toBe(false);
      expect(approve.disabled).toBe(true);
    });

    it("adds another meaning once it has a label", async () => {
      const { view, approve, sent } = await open("municipality");
      await fireEvent.click(view.getByRole("radio", { name: "Add another meaning" }));
      expect(approve.disabled).toBe(true);
      await fireEvent.input(view.getByRole("textbox", { name: /^Meaning/ }), { target: { value: "Religious" } });
      expect(view.getByText("This meaning is already listed above.")).toBeTruthy();
      expect(approve.disabled).toBe(true);
      await fireEvent.input(view.getByRole("textbox", { name: /^Meaning/ }), { target: { value: " administrative " } });
      await fireEvent.click(approve);
      expect(sent()).toEqual(expect.objectContaining({ concept_id: null, sense: "administrative", kind: "term", accepted_target_forms: [], notes: "Seen in chapter 2." }));
    });

    it("asks nothing when only the analysis mentioned the term", async () => {
      const { view, approve, sent } = await open("municipality", [{ ...proposal, usage: undefined }]);
      expect(view.queryByRole("radio")).toBeNull();
      await fireEvent.click(approve);
      // Null asks for a new entry, so the server refuses if there is one by now.
      expect(sent().concept_id).toBeNull();
    });
  });
});
