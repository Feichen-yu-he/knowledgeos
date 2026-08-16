export const documentUploadMaxBytes = 20 * 1024 * 1024;
export const documentUploadAccept = ".pdf,.docx,.md,.markdown,.txt,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/markdown,text/plain";

const supportedExtensions = new Set(["pdf", "docx", "md", "markdown", "txt"]);

export function validateDocumentFile(file: File): string | undefined {
  const extension = file.name.includes(".") ? file.name.split(".").pop()?.toLowerCase() : undefined;

  if (!extension || !supportedExtensions.has(extension)) {
    return "请选择 PDF、DOCX、Markdown 或 TXT 文件。";
  }

  if (file.size > documentUploadMaxBytes) {
    return "文件不能超过 20 MiB。";
  }

  return undefined;
}
