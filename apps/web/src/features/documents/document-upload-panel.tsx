"use client";

import { useId, type ChangeEvent, type DragEvent } from "react";

import type { PendingDocumentFileViewModel } from "./view-models";

export type DocumentUploadPanelProps = {
  files: readonly PendingDocumentFileViewModel[];
  acceptedFormatLabel: string;
  sizeLimitLabel?: string;
  accept?: string;
  allowMultiple?: boolean;
  disabled?: boolean;
  isDropActive?: boolean;
  uploadLabel?: string;
  title?: string;
  description?: string;
  onUpload?: () => void;
  onFilesSelected: (files: readonly File[]) => void;
  onRemoveFile?: (itemKey: string) => void;
};

export function DocumentUploadPanel({
  files,
  acceptedFormatLabel,
  sizeLimitLabel,
  accept,
  allowMultiple = true,
  disabled = false,
  isDropActive = false,
  uploadLabel = "上传文件",
  title = "上传资料",
  description = "选择一个文件上传，服务端接收后会创建异步处理任务。",
  onUpload,
  onFilesSelected,
  onRemoveFile,
}: DocumentUploadPanelProps) {
  const inputId = useId();

  function emitFiles(fileList: FileList | null) {
    if (fileList && fileList.length > 0) {
      const files = Array.from(fileList);
      onFilesSelected(allowMultiple ? files : files.slice(0, 1));
    }
  }

  function handleInputChange(event: ChangeEvent<HTMLInputElement>) {
    emitFiles(event.target.files);
    event.target.value = "";
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (!disabled) {
      emitFiles(event.dataTransfer.files);
    }
  }

  return (
    <section className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel" aria-labelledby={`${inputId}-title`}>
      <div>
        <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">DOCUMENT INGESTION</p>
        <h2 id={`${inputId}-title`} className="mt-2 text-lg font-semibold text-[#16213a]">
          {title}
        </h2>
        <p className="mt-2 text-sm leading-6 text-[#60708b]">{description}</p>
      </div>

      <div
        onDragOver={(event) => event.preventDefault()}
        onDrop={handleDrop}
        className={`mt-5 rounded-xl border-2 border-dashed px-6 py-10 text-center transition ${
          isDropActive ? "border-[#0d8d88] bg-[#edf7f6]" : "border-[#cbd5e1] bg-[#f8fafc]"
        } ${disabled ? "cursor-not-allowed opacity-60" : ""}`}
      >
        <div className="mx-auto grid h-11 w-11 place-items-center rounded-full bg-white text-xl text-[#0d8d88] shadow-sm" aria-hidden="true">
          ↑
        </div>
        <p className="mt-4 text-sm font-medium text-[#16213a]">拖放文件到这里，或从本机选择</p>
        <p className="mt-2 text-xs text-[#60708b]">
          {acceptedFormatLabel}
          {sizeLimitLabel ? ` · ${sizeLimitLabel}` : ""}
        </p>
        <label
          htmlFor={inputId}
          className={`mt-5 inline-flex rounded-lg bg-[#0d8d88] px-4 py-2.5 text-sm font-semibold text-white ${
            disabled ? "pointer-events-none" : "cursor-pointer hover:bg-[#08736f]"
          }`}
        >
          选择文件
        </label>
        <input id={inputId} type="file" multiple={allowMultiple} accept={accept} disabled={disabled} className="sr-only" onChange={handleInputChange} />
      </div>

      {files.length > 0 ? (
        <div className="mt-5">
          <ul className="space-y-2" aria-label="已选择文件">
            {files.map((file) => (
              <li key={file.uiKey} className="flex items-center gap-3 rounded-lg border border-[#e7ecf2] px-4 py-3">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#eef2f7] text-xs font-bold text-[#42526b]" aria-hidden="true">
                  DOC
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-[#16213a]">{file.fileName}</p>
                  <p className={`mt-0.5 text-xs ${file.validationMessage ? "text-[#b42318]" : "text-[#60708b]"}`}>
                    {file.validationMessage ?? file.fileSizeLabel}
                  </p>
                </div>
                {onRemoveFile ? (
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() => onRemoveFile(file.uiKey)}
                    className="rounded-md px-2.5 py-1.5 text-xs font-medium text-[#60708b] hover:bg-[#eef2f7] hover:text-[#16213a] disabled:cursor-not-allowed disabled:opacity-50"
                    aria-label={`移除 ${file.fileName}`}
                  >
                    移除
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
          {onUpload ? (
            <button
              type="button"
              disabled={disabled || files.some((file) => Boolean(file.validationMessage))}
              onClick={onUpload}
              className="mt-4 w-full rounded-lg bg-[#0d8d88] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {uploadLabel}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
