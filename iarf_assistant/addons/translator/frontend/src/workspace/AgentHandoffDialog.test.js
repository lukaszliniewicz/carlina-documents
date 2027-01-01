import { cleanup, fireEvent, render, waitFor } from "@testing-library/svelte";
import { afterEach, expect, it, vi } from "vitest";
import AgentHandoffDialog from "./AgentHandoffDialog.svelte";
import { agentRequest } from "./agent-handoff.js";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("reports only on the message that it shows", async () => {
  let finish;
  const writeText = vi.fn()
    .mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
    .mockResolvedValueOnce()
    .mockRejectedValueOnce(new Error("denied"));
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const view = render(AgentHandoffDialog, { props: { open: true, request: "First message" } });
  const copy = () => fireEvent.click(view.getByRole("button", { name: "Copy message" }));
  const status = () => view.getByRole("status").textContent;

  await copy();
  await view.rerender({ request: "Second message" });
  finish();
  await Promise.resolve();
  expect(status()).toBe("");

  await copy();
  await waitFor(() => expect(status()).toMatch(/^Copied/));
  await copy();
  await waitFor(() => expect(status()).toMatch(/did not allow copying/));
});

it("offers a model only where a model can translate", async () => {
  const onChooseModel = vi.fn();
  const view = render(AgentHandoffDialog, { props: { open: true, request: "Message", onChooseModel } });
  await fireEvent.click(view.getByRole("button", { name: "Choose a model" }));
  expect(onChooseModel).toHaveBeenCalledOnce();
  await view.rerender({ onChooseModel: null });
  expect(view.queryByRole("button", { name: "Choose a model" })).toBeNull();
  expect(view.getByText(/An agent translates this project/)).toBeTruthy();
});

it("names the one request that it is about", () => {
  const message = agentRequest({ id: "project-1", name: "A Book" }, "request-7");
  expect(message).toContain("(project_id project-1)");
  expect(message).toContain("retranslation_request_id request-7");
});
