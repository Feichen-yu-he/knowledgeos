"use client";

import { useEffect, useState } from "react";

import { systemApi } from "@/features/operations/api/system";
import type { HealthResponse } from "@/features/operations/types/system";

type Status = "checking" | "online" | "offline";

export function SystemStatus() {
  const [status, setStatus] = useState<Status>("checking");
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    let current = true;
    systemApi
      .getHealth()
      .then((response) => {
        if (current) {
          setHealth(response);
          setStatus("online");
        }
      })
      .catch(() => current && setStatus("offline"));

    return () => {
      current = false;
    };
  }, []);

  const label = status === "online" ? "后端在线" : status === "offline" ? "后端未连接" : "检查连接";
  const dotColor = status === "online" ? "bg-[#0d8d88]" : status === "offline" ? "bg-amber-500" : "bg-slate-400";

  return (
    <div className="flex items-center justify-between gap-4 rounded-lg bg-[#f5f7fa] px-4 py-3">
      <div className="flex items-center gap-2 text-sm font-medium text-[#16213a]">
        <span className={`h-2.5 w-2.5 rounded-full ${dotColor}`} aria-hidden="true" />
        {label}
      </div>
      {health ? (
        <span className="text-xs text-[#60708b]">
          {health.service} · v{health.version}
        </span>
      ) : null}
    </div>
  );
}
