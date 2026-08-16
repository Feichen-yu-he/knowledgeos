import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DocumentDeleteConfirmation } from "./document-delete-confirmation";

describe("DocumentDeleteConfirmation", () => {
  afterEach(() => {
    cleanup();
  });

  it("explains the soft-delete effect and confirms only on the explicit action", () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn();

    render(
      <DocumentDeleteConfirmation
        fileName="architecture.pdf"
        isDeleting={false}
        onCancel={onCancel}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.getByRole("dialog", { name: "删除“architecture.pdf”吗？" })).toBeDefined();
    expect(screen.getByText("文档将停止检索，向量索引会异步清理；原文件按软删除策略保留。")).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(onCancel).toHaveBeenCalledOnce();
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "确认删除文档" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("prevents repeated confirmation while deleting", () => {
    render(
      <DocumentDeleteConfirmation fileName="architecture.pdf" isDeleting onCancel={vi.fn()} onConfirm={vi.fn()} />,
    );

    expect((screen.getByRole("button", { name: "正在删除…" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "取消" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
