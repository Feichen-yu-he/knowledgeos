"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/features/auth";
import { ApiError } from "@/lib/api/client";

import { knowledgeBaseApi } from "./api";
import type { KnowledgeBaseApiItem } from "./api-types";
import { CreateKnowledgeBaseForm } from "./create-knowledge-base-form";
import { KnowledgeBaseDeleteConfirmation } from "./knowledge-base-delete-confirmation";
import { KnowledgeBaseList } from "./knowledge-base-list";
import { mapKnowledgeBaseToListItemViewModel, mapMemberToRoleViewModel } from "./mappers";
import { MemberRoleList } from "./member-role-list";
import {
  mapDraftToCreateKnowledgeBaseRequest,
  validateCreateKnowledgeBaseDraft,
} from "./validation";
import type {
  CreateKnowledgeBaseDraftViewModel,
  CreateKnowledgeBaseFormErrorsViewModel,
  MemberRoleViewModel,
} from "./view-models";

type RequestState = "idle" | "loading" | "ready" | "error" | "forbidden";

const emptyDraft: CreateKnowledgeBaseDraftViewModel = {
  titleText: "",
  descriptionText: "",
};

function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

function isNetworkFailure(error: unknown): boolean {
  return error instanceof TypeError;
}

function getListErrorDescription(error: unknown): string {
  return isNetworkFailure(error)
    ? "无法连接知识库服务，请检查网络后重新加载。"
    : "知识库服务返回的数据暂时不可用，请稍后重新加载。";
}

function getMembersErrorDescription(error: unknown): string {
  return isNetworkFailure(error)
    ? "无法连接成员服务，请检查网络后重试。"
    : "成员信息暂时不可用，请稍后重试。";
}

type StatusPanelProps = {
  title: string;
  description: string;
  tone?: "neutral" | "warning";
  actionLabel?: string;
  onAction?: () => void;
};

function StatusPanel({ title, description, tone = "neutral", actionLabel, onAction }: StatusPanelProps) {
  const toneClassNames =
    tone === "warning"
      ? "border-[#f3d6ae] bg-[#fffaf3] text-[#8a4b08]"
      : "border-[#dce3ec] bg-white text-[#60708b]";

  return (
    <div className={`rounded-xl border px-5 py-7 text-center ${toneClassNames}`} role={tone === "warning" ? "alert" : "status"}>
      <p className="text-sm font-semibold text-[#16213a]">{title}</p>
      <p className="mx-auto mt-2 max-w-md text-sm leading-6">{description}</p>
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="mt-5 rounded-lg border border-[#cbd5e1] bg-white px-4 py-2 text-sm font-medium text-[#42526b] hover:border-[#0d8d88] hover:text-[#08736f]"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}

function ListSkeleton() {
  return (
    <div className="grid gap-4 md:grid-cols-2" aria-label="正在加载知识库" role="status">
      {[0, 1, 2, 3].map((item) => (
        <div key={item} className="h-48 animate-pulse rounded-xl border border-[#e3e8ef] bg-white p-5">
          <div className="h-4 w-2/5 rounded bg-[#e7ecf2]" />
          <div className="mt-5 h-3 w-full rounded bg-[#eef2f7]" />
          <div className="mt-2 h-3 w-3/4 rounded bg-[#eef2f7]" />
          <div className="mt-8 h-px bg-[#e7ecf2]" />
          <div className="mt-4 h-3 w-1/2 rounded bg-[#eef2f7]" />
        </div>
      ))}
      <span className="sr-only">知识库列表加载中</span>
    </div>
  );
}

export function KnowledgeBaseWorkspace() {
  const { session, refreshSession } = useAuth();
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseApiItem[]>([]);
  const [listState, setListState] = useState<RequestState>("idle");
  const [listErrorDescription, setListErrorDescription] = useState("知识库列表暂时不可用。");
  const [selectedKnowledgeBaseId, setSelectedKnowledgeBaseId] = useState<string | null>(null);
  const [members, setMembers] = useState<MemberRoleViewModel[]>([]);
  const [membersState, setMembersState] = useState<RequestState>("idle");
  const [membersErrorDescription, setMembersErrorDescription] = useState("成员信息暂时不可用。");
  const [membersKnowledgeBaseId, setMembersKnowledgeBaseId] = useState<string | null>(null);
  const [membersReloadKey, setMembersReloadKey] = useState(0);
  const [draft, setDraft] = useState<CreateKnowledgeBaseDraftViewModel>(emptyDraft);
  const [formErrors, setFormErrors] = useState<CreateKnowledgeBaseFormErrorsViewModel>({});
  const [isCreating, setIsCreating] = useState(false);
  const [createMessage, setCreateMessage] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [knowledgeBasePendingDeletion, setKnowledgeBasePendingDeletion] = useState<KnowledgeBaseApiItem | null>(null);
  const [deletingKnowledgeBaseId, setDeletingKnowledgeBaseId] = useState<string | null>(null);

  // Role visibility is an experience optimization only. The backend remains the authorization boundary.
  const canCreateKnowledgeBase =
    session?.roles.some((role) => role === "admin" || role === "knowledge_manager") ?? false;

  const applyKnowledgeBaseList = useCallback((items: KnowledgeBaseApiItem[], preferredId?: string) => {
    setKnowledgeBases(items);
    setSelectedKnowledgeBaseId((currentId) => {
      if (preferredId && items.some((item) => item.id === preferredId)) {
        return preferredId;
      }

      if (currentId && items.some((item) => item.id === currentId)) {
        return currentId;
      }

      return items[0]?.id ?? null;
    });
  }, []);

  useEffect(() => {
    let active = true;

    void knowledgeBaseApi
      .list()
      .then((response) => {
        if (active) {
          applyKnowledgeBaseList(response.items);
          setListState("ready");
        }
      })
      .catch((error: unknown) => {
        if (!active) {
          return;
        }

        if (isUnauthorized(error)) {
          void refreshSession();
          return;
        }

        setListErrorDescription(getListErrorDescription(error));
        setListState(isForbidden(error) ? "forbidden" : "error");
      });

    return () => {
      active = false;
    };
  }, [applyKnowledgeBaseList, refreshSession]);

  const loadKnowledgeBases = useCallback(async () => {
    setListState("loading");

    try {
      const response = await knowledgeBaseApi.list();
      applyKnowledgeBaseList(response.items);
      setListState("ready");
    } catch (error) {
      if (isUnauthorized(error)) {
        await refreshSession();
        return;
      }

      setListErrorDescription(getListErrorDescription(error));
      setListState(isForbidden(error) ? "forbidden" : "error");
    }
  }, [applyKnowledgeBaseList, refreshSession]);

  useEffect(() => {
    if (!selectedKnowledgeBaseId) {
      return;
    }

    let active = true;

    void knowledgeBaseApi
      .listMembers(selectedKnowledgeBaseId)
      .then((response) => {
        if (active) {
          setMembersKnowledgeBaseId(selectedKnowledgeBaseId);
          setMembers(response.items.map(mapMemberToRoleViewModel));
          setMembersState("ready");
        }
      })
      .catch(async (error: unknown) => {
        if (!active) {
          return;
        }

        if (isUnauthorized(error)) {
          await refreshSession();
          return;
        }

        setMembersErrorDescription(getMembersErrorDescription(error));
        setMembersKnowledgeBaseId(selectedKnowledgeBaseId);
        setMembersState(isForbidden(error) ? "forbidden" : "error");
      });

    return () => {
      active = false;
    };
  }, [membersReloadKey, refreshSession, selectedKnowledgeBaseId]);

  const listItems = useMemo(
    () => knowledgeBases.map(mapKnowledgeBaseToListItemViewModel),
    [knowledgeBases],
  );
  const selectedKnowledgeBase = knowledgeBases.find((item) => item.id === selectedKnowledgeBaseId) ?? null;
  const canDeleteSelectedKnowledgeBase =
    canCreateKnowledgeBase || selectedKnowledgeBase?.member_role === "owner";
  const selectedMembersState =
    selectedKnowledgeBaseId && membersKnowledgeBaseId !== selectedKnowledgeBaseId ? "loading" : membersState;

  async function handleCreate(value: CreateKnowledgeBaseDraftViewModel) {
    const nextErrors = validateCreateKnowledgeBaseDraft(value);
    setFormErrors(nextErrors);
    setCreateMessage(null);
    setCreateError(null);

    if (Object.keys(nextErrors).length > 0) {
      return;
    }

    const requestBody = mapDraftToCreateKnowledgeBaseRequest(value);
    const previousIds = new Set(knowledgeBases.map((item) => item.id));
    setIsCreating(true);

    try {
      await knowledgeBaseApi.create(requestBody);
      setDraft(emptyDraft);
      setCreateMessage("知识库已创建，正在刷新列表。");

      try {
        setListState("loading");
        const response = await knowledgeBaseApi.list();
        const newKnowledgeBases = response.items.filter((item) => !previousIds.has(item.id));
        const createdKnowledgeBase =
          newKnowledgeBases.find((item) => item.name === requestBody.name) ?? newKnowledgeBases[0];

        applyKnowledgeBaseList(response.items, createdKnowledgeBase?.id);
        setListState("ready");
        setCreateMessage(
          createdKnowledgeBase
            ? "知识库已创建并选中，你现在可以查看所有者和成员信息。"
            : "知识库已创建，列表已刷新。",
        );
      } catch (error) {
        if (isUnauthorized(error)) {
          await refreshSession();
          return;
        }

        setListErrorDescription(getListErrorDescription(error));
        setListState(isForbidden(error) ? "forbidden" : "error");
        setCreateMessage("知识库已创建，但列表刷新失败。请重新加载列表，避免重复创建。");
      }
    } catch (error) {
      if (isUnauthorized(error)) {
        await refreshSession();
        return;
      }

      if (isForbidden(error)) {
        setCreateError("当前账号没有创建知识库的权限。权限由服务端统一判定。");
      } else if (isNetworkFailure(error)) {
        setCreateError("无法连接知识库服务，请检查网络后重试。");
      } else {
        setCreateError("知识库创建失败，请稍后重试。");
      }
    } finally {
      setIsCreating(false);
    }
  }

  async function handleDeleteKnowledgeBaseConfirmed() {
    if (!knowledgeBasePendingDeletion || deletingKnowledgeBaseId) {
      return;
    }

    const knowledgeBaseId = knowledgeBasePendingDeletion.id;
    setDeletingKnowledgeBaseId(knowledgeBaseId);

    try {
      await knowledgeBaseApi.delete(knowledgeBaseId);
      setKnowledgeBasePendingDeletion(null);
      setMembers([]);
      setMembersKnowledgeBaseId(null);
      await loadKnowledgeBases();
    } catch (error) {
      if (isUnauthorized(error)) {
        await refreshSession();
        return;
      }

      if (isForbidden(error)) {
        setCreateError("当前账号没有删除该知识库的权限。权限由服务端统一判定。");
      } else if (isNetworkFailure(error)) {
        setCreateError("无法连接知识库服务，请检查网络后重试。");
      } else {
        setCreateError("知识库删除失败，请稍后重试。");
      }
      setKnowledgeBasePendingDeletion(null);
    } finally {
      setDeletingKnowledgeBaseId(null);
    }
  }

  function renderKnowledgeBaseList() {
    if (listState === "loading" || listState === "idle") {
      return <ListSkeleton />;
    }

    if (listState === "forbidden") {
      return (
        <StatusPanel
          title="无法查看知识库"
          description="当前账号没有访问知识库列表的权限。如需访问，请联系空间管理员。"
          tone="warning"
        />
      );
    }

    if (listState === "error") {
      return (
        <StatusPanel
          title="知识库列表加载失败"
          description={listErrorDescription}
          tone="warning"
          actionLabel="重新加载"
          onAction={() => void loadKnowledgeBases()}
        />
      );
    }

    return (
      <KnowledgeBaseList
        items={listItems}
        selectedItemKey={selectedKnowledgeBaseId ?? undefined}
        emptyDescription={
          canCreateKnowledgeBase
            ? "使用右侧表单创建第一个知识库，开始整理企业资料。"
            : "当前账号还没有可访问的知识库。"
        }
        onSelect={setSelectedKnowledgeBaseId}
      />
    );
  }

  function renderMembers() {
    if (!selectedKnowledgeBase) {
      return (
        <StatusPanel
          title="尚未选择知识库"
          description="从左侧选择一个知识库后，可在这里查看服务端返回的成员角色。"
        />
      );
    }

    if (selectedMembersState === "loading" || selectedMembersState === "idle") {
      return <StatusPanel title="正在加载成员" description="正在读取该知识库的成员范围与角色。" />;
    }

    if (selectedMembersState === "forbidden") {
      return (
        <StatusPanel
          title="无法查看成员"
          description="当前账号没有查看该知识库成员的权限。"
          tone="warning"
        />
      );
    }

    if (selectedMembersState === "error") {
      return (
        <StatusPanel
          title="成员列表加载失败"
          description={membersErrorDescription}
          tone="warning"
          actionLabel="重新加载"
          onAction={() => {
            setMembersKnowledgeBaseId(null);
            setMembersReloadKey((value) => value + 1);
          }}
        />
      );
    }

    return <MemberRoleList members={members} emptyMessage="该知识库暂未返回成员信息。" />;
  }

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1.55fr)_minmax(340px,0.75fr)]">
      <section aria-labelledby="knowledge-base-list-title">
        <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">AUTHORIZED SPACES</p>
            <h2 id="knowledge-base-list-title" className="mt-2 text-xl font-semibold text-[#16213a]">
              可访问的知识库
            </h2>
            <p className="mt-1 text-sm text-[#60708b]">列表内容与成员角色均以后端授权结果为准。</p>
          </div>
          {listState === "ready" ? (
            <span className="rounded-full border border-[#dce3ec] bg-white px-3 py-1.5 text-xs font-medium text-[#60708b]">
              {knowledgeBases.length} 个空间
            </span>
          ) : null}
        </div>

        {createMessage ? (
          <p className="mb-4 rounded-lg border border-[#b9dfdc] bg-[#edf7f6] px-4 py-3 text-sm text-[#08736f]" role="status">
            {createMessage}
          </p>
        ) : null}
        {renderKnowledgeBaseList()}
      </section>

      <aside className="space-y-6">
        <section className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel" aria-labelledby="member-list-title">
          <div className="mb-5 border-l-2 border-[#0d8d88] pl-4">
            <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">MEMBERSHIP</p>
            <h2 id="member-list-title" className="mt-2 text-lg font-semibold text-[#16213a]">
              {selectedKnowledgeBase?.name ?? "成员与角色"}
            </h2>
            <p className="mt-1 text-sm text-[#60708b]">仅展示服务端返回的当前成员范围。</p>
          </div>
          {renderMembers()}

          {selectedKnowledgeBase && canDeleteSelectedKnowledgeBase ? (
            <div className="mt-6 border-t border-[#e7ecf2] pt-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-[#16213a]">删除知识库</p>
                  <p className="mt-1 text-xs leading-5 text-[#60708b]">
                    {selectedKnowledgeBase.document_count > 0
                      ? "删除前请先移除库内所有文档。"
                      : "仅空知识库可删除，删除后不可恢复。"}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={
                    deletingKnowledgeBaseId === selectedKnowledgeBase.id ||
                    selectedKnowledgeBase.document_count > 0
                  }
                  onClick={() => setKnowledgeBasePendingDeletion(selectedKnowledgeBase)}
                  className="rounded-lg border border-[#e9a8a1] bg-white px-3 py-2 text-xs font-semibold text-[#912018] hover:bg-[#fff0ee] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {deletingKnowledgeBaseId === selectedKnowledgeBase.id ? "正在删除…" : "删除知识库"}
                </button>
              </div>
            </div>
          ) : null}
        </section>

        {canCreateKnowledgeBase ? (
          <div>
            {createError ? (
              <p className="mb-3 rounded-lg border border-[#f3d6ae] bg-[#fffaf3] px-4 py-3 text-sm text-[#8a4b08]" role="alert">
                {createError}
              </p>
            ) : null}
            <CreateKnowledgeBaseForm
              value={draft}
              errors={formErrors}
              disabled={isCreating}
              submitLabel={isCreating ? "正在创建…" : "创建知识库"}
              onChange={(value) => {
                setDraft(value);
                setFormErrors({});
                setCreateError(null);
              }}
              onSubmit={(value) => void handleCreate(value)}
            />
          </div>
        ) : null}
      </aside>

      {knowledgeBasePendingDeletion ? (
        <KnowledgeBaseDeleteConfirmation
          knowledgeBaseName={knowledgeBasePendingDeletion.name}
          isDeleting={deletingKnowledgeBaseId === knowledgeBasePendingDeletion.id}
          onCancel={() => setKnowledgeBasePendingDeletion(null)}
          onConfirm={() => void handleDeleteKnowledgeBaseConfirmed()}
        />
      ) : null}
    </div>
  );
}
