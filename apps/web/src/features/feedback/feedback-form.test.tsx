import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FeedbackApi } from "./api-types";
import { FeedbackForm } from "./feedback-form";

const submittedFeedback: FeedbackApi = {
  id: "9d0f2b1a-4c6e-4b8a-9d5f-2e1a0b3c4d5e",
  message_id: "a1b2c3d4-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
  rating: "helpful",
  reason: null,
  created_at: "2026-08-16T10:06:00Z",
  updated_at: "2026-08-16T10:06:00Z",
};

describe("FeedbackForm", () => {
  afterEach(() => {
    cleanup();
  });

  it("submits a helpful rating without a reason", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<FeedbackForm current={null} onSubmit={onSubmit} />);

    fireEvent.click(screen.getByRole("button", { name: "有帮助" }));
    fireEvent.click(screen.getByRole("button", { name: "提交反馈" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ rating: "helpful", reason: "" }));
  });

  it("shows an optional reason when not-helpful and includes it in the submit", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<FeedbackForm current={null} onSubmit={onSubmit} />);

    fireEvent.click(screen.getByRole("button", { name: "无帮助" }));

    const reasonInput = screen.getByLabelText("原因（可选）");
    fireEvent.change(reasonInput, { target: { value: "没有引用到相关章节" } });
    fireEvent.click(screen.getByRole("button", { name: "提交反馈" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({ rating: "not_helpful", reason: "没有引用到相关章节" }),
    );
  });

  it("shows the current submitted feedback and overwrites on resubmit", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(<FeedbackForm current={submittedFeedback} onSubmit={onSubmit} />);

    expect(screen.getByText(/已提交反馈：有帮助/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "有帮助" }).getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "无帮助" }));
    fireEvent.click(screen.getByRole("button", { name: "提交反馈" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ rating: "not_helpful", reason: "" }));
  });

  it("surfaces a submission failure without losing the selection", async () => {
    const onSubmit = vi.fn().mockRejectedValue(new Error("boom"));
    render(<FeedbackForm current={null} onSubmit={onSubmit} />);

    fireEvent.click(screen.getByRole("button", { name: "有帮助" }));
    fireEvent.click(screen.getByRole("button", { name: "提交反馈" }));

    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("反馈提交失败"));
    expect(screen.getByRole("button", { name: "有帮助" }).getAttribute("aria-pressed")).toBe("true");
  });
});
