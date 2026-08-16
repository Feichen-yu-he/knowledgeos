import { describe, expect, it } from "vitest";

import { documentUploadMaxBytes, validateDocumentFile } from "./file-validation";

function createFile(name: string, size: number): File {
  return { name, size } as File;
}

describe("document file experience validation", () => {
  it.each(["guide.pdf", "guide.docx", "guide.md", "guide.markdown", "guide.txt"])(
    "accepts supported file %s",
    (name) => {
      expect(validateDocumentFile(createFile(name, 1024))).toBeUndefined();
    },
  );

  it("rejects an unsupported extension", () => {
    expect(validateDocumentFile(createFile("guide.exe", 1024))).toBe(
      "请选择 PDF、DOCX、Markdown 或 TXT 文件。",
    );
  });

  it("rejects a file over 20 MiB", () => {
    expect(validateDocumentFile(createFile("large.pdf", documentUploadMaxBytes + 1))).toBe(
      "文件不能超过 20 MiB。",
    );
  });
});
