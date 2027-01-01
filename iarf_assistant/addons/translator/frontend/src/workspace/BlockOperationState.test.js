import { cleanup, fireEvent, render } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import BlockOperationState from "./BlockOperationState.svelte";

afterEach(() => cleanup());

describe("BlockOperationState", () => {
  it("renders partial completion as a warning with a deliberate new-operation hint", () => {
    const view = render(BlockOperationState, {
      props: {
        operation: {
          id: "operation-1",
          state: "partial",
          progress: 50,
          message: "Translation paused at window 2; completed windows were preserved.",
          block_failure: { recovery_action: "translate_remaining" }
        }
      }
    });

    const state = view.getByTestId("block-operation-state");
    expect(state.className).toContain("partial");
    expect(state.textContent).toContain("Partly translated");
    expect(view.getByTestId("block-operation-guidance").textContent).toContain("Start a new translation");
  });

  it("says why an answer was rejected", () => {
    const operation = (codes) => ({
      id: "operation-1",
      state: "partial",
      block_failure: { recovery_action: "translate_remaining", validation_codes: codes }
    });
    const view = render(BlockOperationState, { props: { operation: operation(["window-response-json", "missing-note"]) } });
    expect(view.getByTestId("block-operation-reason").textContent).toBe(
      "The last answer was rejected: window-response-json, missing-note"
    );
    view.unmount();

    const silent = render(BlockOperationState, { props: { operation: operation([]) } });
    expect(silent.queryByTestId("block-operation-reason")).toBeNull();
  });

  it("keeps cancellation visibly active and prevents duplicate stop requests", async () => {
    const onStop = vi.fn();
    const running = render(BlockOperationState, {
      props: {
        operation: { id: "operation-1", state: "running", progress: 50 },
        canStop: true,
        onStop
      }
    });
    await fireEvent.click(running.getByRole("button", { name: "Stop translation" }));
    expect(onStop).toHaveBeenCalledOnce();
    running.unmount();

    const stopping = render(BlockOperationState, {
      props: {
        operation: {
          id: "operation-1",
          state: "cancel_requested",
          progress: 50,
          message: "Cancellation requested; waiting for a safe worker boundary."
        },
        canStop: true
      }
    });
    expect(stopping.getByText("Stopping the translation")).toBeTruthy();
    expect(stopping.getByRole("button", { name: "Stopping..." }).disabled).toBe(true);
    expect(stopping.getByTestId("block-operation-state").className).toContain("busy");
  });

  it("tells a run that waits for an agent from one that an agent works on", async () => {
    const operation = { id: "op-1", state: "running", message: "", agent: { state: "waiting", last_activity_at: null } };
    const view = render(BlockOperationState, { operation, canStop: true, agentMessage: "Go on" });
    expect(view.getByText("Waiting for an AI agent")).toBeTruthy();
    expect(view.getByRole("button", { name: "Copy message for your agent" })).toBeTruthy();

    await view.rerender({ operation: { ...operation, agent: { state: "working", last_activity_at: "2026-12-31T10:00:00Z" } } });
    expect(view.getByText("An AI agent is translating")).toBeTruthy();
    expect(view.getByText(/Last activity/)).toBeTruthy();
    expect(view.queryByRole("button", { name: "Copy message for your agent" })).toBeNull();
  });
});
