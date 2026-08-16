import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DocumentProcessingTaskList } from "./document-processing-task-list";

describe("DocumentProcessingTaskList version actions", () => {
  afterEach(() => {
    cleanup();
  });

  it("exposes a version update only when the mapped task authorizes it", () => {
    const onVersionUpdate = vi.fn();
    render(
      <DocumentProcessingTaskList
        tasks={[
          {
            uiKey: "current-document",
            fileName: "handbook.md",
            fileMetaLabel: "v1 · 当前版本 · 1 KiB · text/markdown",
            knowledgeBaseLabel: "工程知识库",
            stageLabel: "处理完成",
            updatedTimeLabel: "2026/08/15 12:00",
            status: { statusLabel: "处理成功", tone: "success" },
            versionUpdate: { enabled: true },
          },
          {
            uiKey: "historical-document",
            fileName: "handbook.md",
            fileMetaLabel: "v0 · 历史版本 · 1 KiB · text/markdown",
            knowledgeBaseLabel: "工程知识库",
            stageLabel: "处理完成",
            updatedTimeLabel: "2026/08/14 12:00",
            status: { statusLabel: "处理成功", tone: "success" },
          },
        ]}
        onVersionUpdate={onVersionUpdate}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "上传新版本" }));
    expect(onVersionUpdate).toHaveBeenCalledWith("current-document");
    expect(screen.getAllByRole("button", { name: "上传新版本" })).toHaveLength(1);
  });
});
