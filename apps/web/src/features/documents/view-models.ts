export type DocumentStatusTone = "neutral" | "info" | "success" | "warning" | "danger";

export type DocumentStatusViewModel = {
  statusLabel: string;
  tone: DocumentStatusTone;
  assistiveText?: string;
};

export type PendingDocumentFileViewModel = {
  uiKey: string;
  fileName: string;
  fileSizeLabel: string;
  validationMessage?: string;
};

export type DocumentFailureViewModel = {
  reasonText: string;
  supportingText?: string;
  retryLabel?: string;
  retryEnabled: boolean;
  retryPending?: boolean;
};

export type DocumentDeleteViewModel = {
  enabled: boolean;
  pending?: boolean;
};

export type DocumentVersionUpdateViewModel = {
  enabled: boolean;
  pending?: boolean;
};

export type DocumentProcessingTaskViewModel = {
  uiKey: string;
  fileName: string;
  fileMetaLabel: string;
  knowledgeBaseLabel: string;
  stageLabel: string;
  updatedTimeLabel: string;
  status: DocumentStatusViewModel;
  progressPercentage?: number;
  progressLabel?: string;
  failure?: DocumentFailureViewModel;
  versionUpdate?: DocumentVersionUpdateViewModel;
  deletion?: DocumentDeleteViewModel;
};
