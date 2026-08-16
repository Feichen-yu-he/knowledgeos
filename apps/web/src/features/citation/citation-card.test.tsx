import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CitationCard } from "./citation-card";
import type { CitationViewModel } from "./view-models";

const citation: CitationViewModel = {
  uiKey: "citation-E1",
  evidenceId: "E1",
  sourceLabel: "KnowledgeOS 技术方案.pdf",
  versionLabel: "v1",
  locationLabel: "安全设计 · 第 8 页",
  snapshotText: "租户隔离由 API 层根据当前用户会话动态计算。",
};

describe("CitationCard", () => {
  afterEach(() => {
    cleanup();
  });

  it("shows display metadata and hides the snapshot by default", () => {
    render(<CitationCard citation={citation} />);

    expect(screen.getByText("KnowledgeOS 技术方案.pdf")).toBeTruthy();
    expect(screen.getByText("v1 · 安全设计 · 第 8 页")).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看原文" })).toBeTruthy();
    expect(screen.queryByText(/租户隔离由 API 层/)).toBeNull();
  });

  it("expands to reveal the chunk snapshot", () => {
    render(<CitationCard citation={citation} />);

    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));

    expect(screen.getByText("租户隔离由 API 层根据当前用户会话动态计算。")).toBeTruthy();
    expect(screen.getByRole("button", { name: "收起原文" })).toBeTruthy();
  });

  it("never renders internal object ids", () => {
    render(<CitationCard citation={citation} />);
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));

    const internalMarkers = ["document_id", "chunk_id", "tenant_id", "knowledge_base_id"];
    for (const marker of internalMarkers) {
      expect(screen.queryByText(new RegExp(marker, "i"))).toBeNull();
    }
  });
});
