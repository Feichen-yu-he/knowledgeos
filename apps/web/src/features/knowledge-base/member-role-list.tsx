import type { MemberRoleTone, MemberRoleViewModel } from "./view-models";

export type MemberRoleListProps = {
  members: readonly MemberRoleViewModel[];
  emptyMessage?: string;
};

const roleToneClassNames: Record<MemberRoleTone, string> = {
  primary: "bg-[#edf7f6] text-[#08736f]",
  neutral: "bg-[#eef2f7] text-[#42526b]",
  muted: "bg-[#f5f7fa] text-[#60708b]",
};

export function MemberRoleList({ members, emptyMessage = "暂无成员信息" }: MemberRoleListProps) {
  if (members.length === 0) {
    return <p className="rounded-lg bg-[#f5f7fa] px-4 py-5 text-center text-sm text-[#60708b]">{emptyMessage}</p>;
  }

  return (
    <ul className="divide-y divide-[#e7ecf2] rounded-xl border border-[#dce3ec] bg-white" aria-label="知识库成员角色">
      {members.map((member) => (
        <li key={member.uiKey} className="flex items-center gap-3 px-4 py-3.5">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[#16213a] text-xs font-semibold text-white" aria-hidden="true">
            {member.avatarText}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-[#16213a]">{member.displayName}</p>
            {member.secondaryText ? <p className="mt-0.5 truncate text-xs text-[#60708b]">{member.secondaryText}</p> : null}
          </div>
          <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${roleToneClassNames[member.roleTone ?? "neutral"]}`}>
            {member.roleLabel}
          </span>
        </li>
      ))}
    </ul>
  );
}
