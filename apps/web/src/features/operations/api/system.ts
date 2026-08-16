import { request } from "@/lib/api/client";
import type { HealthResponse } from "@/features/operations/types/system";

export const systemApi = {
  getHealth: () => request<HealthResponse>("/health", { method: "GET", cache: "no-store" }),
};
