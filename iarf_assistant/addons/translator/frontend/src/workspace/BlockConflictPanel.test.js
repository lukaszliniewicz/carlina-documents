import { cleanup, render } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";
import BlockConflictPanel from "./BlockConflictPanel.svelte";

afterEach(cleanup);

describe("BlockConflictPanel", () => {
  it("shows the newer description of an image, which has no other text", () => {
    const editor = { content: "", fields: [{ name: "alt", value: "A newer map" }] };
    const view = render(BlockConflictPanel, { props: { conflict: { block: { target: { editor } } } } });
    expect(view.getByRole("alert").textContent).toContain("Newer alt: A newer map");
  });
});
