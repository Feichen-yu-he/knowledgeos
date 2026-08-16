"use client";

import { useId, type FormEvent } from "react";

import type {
  CreateKnowledgeBaseDraftViewModel,
  CreateKnowledgeBaseFormErrorsViewModel,
} from "./view-models";
import { knowledgeBaseNameMaxLength } from "./validation";

export type CreateKnowledgeBaseFormProps = {
  value: CreateKnowledgeBaseDraftViewModel;
  errors?: CreateKnowledgeBaseFormErrorsViewModel;
  disabled?: boolean;
  submitLabel?: string;
  onChange: (value: CreateKnowledgeBaseDraftViewModel) => void;
  onSubmit: (value: CreateKnowledgeBaseDraftViewModel) => void;
  onCancel?: () => void;
};

export function CreateKnowledgeBaseForm({
  value,
  errors,
  disabled = false,
  submitLabel = "创建知识库",
  onChange,
  onSubmit,
  onCancel,
}: CreateKnowledgeBaseFormProps) {
  const fieldId = useId();
  const titleDescriptionIds = `${fieldId}-title-hint${errors?.titleText ? ` ${fieldId}-title-error` : ""}`;
  const descriptionDescriptionIds = `${fieldId}-description-hint${errors?.descriptionText ? ` ${fieldId}-description-error` : ""}`;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit(value);
  }

  return (
    <form className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel" onSubmit={handleSubmit}>
      <div>
        <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">NEW KNOWLEDGE BASE</p>
        <h2 className="mt-2 text-lg font-semibold text-[#16213a]">创建知识库</h2>
        <p className="mt-2 text-sm leading-6 text-[#60708b]">创建后你将成为该知识库的所有者，并可开始整理资料。</p>
      </div>

      <div className="mt-6 space-y-5">
        <div>
          <label htmlFor={`${fieldId}-title`} className="text-sm font-medium text-[#16213a]">
            知识库名称
          </label>
          <input
            id={`${fieldId}-title`}
            type="text"
            value={value.titleText}
            disabled={disabled}
            required
            maxLength={knowledgeBaseNameMaxLength}
            aria-invalid={Boolean(errors?.titleText)}
            aria-describedby={titleDescriptionIds}
            onChange={(event) => onChange({ ...value, titleText: event.target.value })}
            className="mt-2 w-full rounded-lg border border-[#cbd5e1] bg-white px-3.5 py-2.5 text-sm text-[#16213a] placeholder:text-[#94a3b8] disabled:cursor-not-allowed disabled:bg-[#f5f7fa]"
            placeholder="例如：产品与技术资料"
          />
          <p id={`${fieldId}-title-hint`} className="mt-2 text-xs text-[#8491a6]">
            必填，最多 {knowledgeBaseNameMaxLength} 个字符 · {value.titleText.length}/{knowledgeBaseNameMaxLength}
          </p>
          {errors?.titleText ? (
            <p id={`${fieldId}-title-error`} className="mt-2 text-xs text-[#b42318]">
              {errors.titleText}
            </p>
          ) : null}
        </div>

        <div>
          <label htmlFor={`${fieldId}-description`} className="text-sm font-medium text-[#16213a]">
            简介
          </label>
          <textarea
            id={`${fieldId}-description`}
            rows={4}
            value={value.descriptionText}
            disabled={disabled}
            aria-invalid={Boolean(errors?.descriptionText)}
            aria-describedby={descriptionDescriptionIds}
            onChange={(event) => onChange({ ...value, descriptionText: event.target.value })}
            className="mt-2 w-full resize-y rounded-lg border border-[#cbd5e1] bg-white px-3.5 py-2.5 text-sm leading-6 text-[#16213a] placeholder:text-[#94a3b8] disabled:cursor-not-allowed disabled:bg-[#f5f7fa]"
            placeholder="说明这个知识库收录哪些资料"
          />
          <p id={`${fieldId}-description-hint`} className="mt-2 text-xs text-[#8491a6]">
            选填 · 已输入 {value.descriptionText.length} 个字符
          </p>
          {errors?.descriptionText ? (
            <p id={`${fieldId}-description-error`} className="mt-2 text-xs text-[#b42318]">
              {errors.descriptionText}
            </p>
          ) : null}
        </div>
      </div>

      <div className="mt-6 flex flex-wrap justify-end gap-3 border-t border-[#e7ecf2] pt-5">
        {onCancel ? (
          <button
            type="button"
            disabled={disabled}
            onClick={onCancel}
            className="rounded-lg border border-[#cbd5e1] px-4 py-2.5 text-sm font-medium text-[#42526b] disabled:cursor-not-allowed disabled:opacity-50"
          >
            取消
          </button>
        ) : null}
        <button
          type="submit"
          disabled={disabled}
          className="rounded-lg bg-[#0d8d88] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {submitLabel}
        </button>
      </div>
    </form>
  );
}
