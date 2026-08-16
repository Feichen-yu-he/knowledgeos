import { describe, expect, it } from "vitest";

import { mapCitationToViewModel } from "./mappers";

describe("mapCitationToViewModel", () => {
  it("labels source, version and location", () => {
    const viewModel = mapCitationToViewModel({
      evidence_id: "E2",
      original_filename: "操作手册.pdf",
      document_version: 3,
      section_path: ["第三章", "维护步骤"],
      page_number: 12,
      title: null,
      chunk_snapshot: "断开电源后等待 30 秒。",
      ordinal: 1,
    });

    expect(viewModel).toMatchObject({
      uiKey: "citation-E2",
      evidenceId: "E2",
      sourceLabel: "操作手册.pdf",
      versionLabel: "v3",
      locationLabel: "第三章 / 维护步骤 · 第 12 页",
      snapshotText: "断开电源后等待 30 秒。",
    });
  });

  it("falls back to the title and tolerates missing section/page", () => {
    const viewModel = mapCitationToViewModel({
      evidence_id: "E1",
      original_filename: null,
      document_version: 1,
      section_path: null,
      page_number: null,
      title: "企业制度汇编",
      chunk_snapshot: "所有对外承诺需经法务复核。",
      ordinal: 0,
    });

    expect(viewModel.sourceLabel).toBe("企业制度汇编");
    expect(viewModel.locationLabel).toBe("未标注章节");
  });
});
