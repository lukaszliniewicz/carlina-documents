import { cleanup, render } from "@testing-library/svelte";
import { afterEach, expect, it } from "vitest";
import TextInputDialog from "./TextInputDialog.svelte";

afterEach(cleanup);

it("offers the present value each time it opens", async () => {
  const view = render(TextInputDialog, { props: { open: false, label: "Name" } });
  await view.rerender({ open: true, initialValue: "First" });
  expect(view.getByLabelText("Name").value).toBe("First");
  await view.rerender({ open: false });
  await view.rerender({ open: true, initialValue: "Second" });
  expect(view.getByLabelText("Name").value).toBe("Second");
});
