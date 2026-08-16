"use client";

import { LogoutButton } from "./logout-button";
import { useAuth } from "./auth-provider";

function getAvatarText(displayName: string, email: string): string {
  return (displayName.trim() || email.trim() || "U").slice(0, 1).toUpperCase();
}

export function CurrentUserPanel() {
  const { session } = useAuth();

  if (!session) {
    return null;
  }

  const { user, tenant, roles } = session;
  const displayName = user.display_name.trim() || user.email;

  return (
    <section className="mt-5 border-t border-white/10 px-3 pt-5 lg:mt-auto" aria-label="当前用户">
      <div className="flex min-w-0 items-center gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[#0d8d88] text-xs font-bold text-white" aria-hidden="true">
          {getAvatarText(displayName, user.email)}
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-white">{displayName}</p>
          <p className="truncate text-xs text-slate-500">{user.email}</p>
          <p className="truncate text-xs text-slate-500">{tenant.name}</p>
        </div>
      </div>
      <p className="mt-3 break-words text-xs leading-5 text-slate-400">{roles.length > 0 ? roles.join(" · ") : "当前成员"}</p>
      <LogoutButton />
    </section>
  );
}
