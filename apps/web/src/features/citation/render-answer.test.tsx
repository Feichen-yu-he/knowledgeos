import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AnswerText } from "./render-answer";

const citations = [
  {
    uiKey: "citation-E1",
    evidenceId: "E1",
    sourceLabel: "KnowledgeOS 技术方案.pdf",
    versionLabel: "v1",
    locationLabel: "安全设计",
    snapshotText: "快照一",
  },
  {
    uiKey: "citation-E2",
    evidenceId: "E2",
    sourceLabel: "操作手册.pdf",
    versionLabel: "v3",
    locationLabel: "第三章",
    snapshotText: "快照二",
  },
];

describe("AnswerText", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders plain text without markers as-is", () => {
    render(<AnswerText content="租户隔离在 API 层完成。" citations={[]} />);
    expect(screen.getByText("租户隔离在 API 层完成。")).toBeTruthy();
  });

  it("turns known [En] markers into citation markers", () => {
    render(<AnswerText content="结论在[E1]；例外见[E2]。" citations={citations} />);

    expect(screen.getByRole("button", { name: "查看来源 E1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看来源 E2" })).toBeTruthy();
    expect(screen.queryByText("[E1]")).toBeNull();
  });

  it("leaves unknown markers as plain text instead of fabricating a source", () => {
    render(<AnswerText content="结论见[E99]。" citations={citations} />);

    expect(screen.queryByRole("button", { name: "查看来源 E99" })).toBeNull();
    expect(screen.getByText("[E99]")).toBeTruthy();
  });
});
