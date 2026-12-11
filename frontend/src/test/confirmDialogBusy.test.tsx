import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ConfirmDialog } from "../components/ui";

// Live: executing an Enable approval takes ~40s; the Execute button stayed clickable and five extra clicks were sent.
describe("ConfirmDialog while its action runs", () => {
  it("disables the confirm button and says it is working, so a slow action can't be sent twice", () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog open title="Execute the approved change?" confirmLabel="Execute" busy busyLabel="Executing… this can take a minute"
      onConfirm={onConfirm} onCancel={() => {}} />);
    const btn = screen.getByRole("button", { name: "Executing… this can take a minute" });
    expect(btn).toBeDisabled();
    fireEvent.click(btn);
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Execute" })).toBeNull();
  });

  it("confirms normally when idle", () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog open title="Execute?" confirmLabel="Execute" onConfirm={onConfirm} onCancel={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Execute" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });
});
