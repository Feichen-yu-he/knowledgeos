import { describe, expect, it } from "vitest";

import { mapDraftToCreateKnowledgeBaseRequest, validateCreateKnowledgeBaseDraft } from "./validation";

describe("create knowledge base request mapping", () => {
  it("trims the name and maps an empty description to null", () => {
    expect(
      mapDraftToCreateKnowledgeBaseRequest({
        titleText: "  产品资料  ",
        descriptionText: "   ",
      }),
    ).toEqual({
      name: "产品资料",
      description: null,
    });
  });

  it("rejects a whitespace-only name", () => {
    expect(
      validateCreateKnowledgeBaseDraft({
        titleText: "   ",
        descriptionText: "",
      }),
    ).toEqual({ titleText: "请输入知识库名称。" });
  });
});
