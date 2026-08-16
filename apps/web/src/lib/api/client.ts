export type QueryValue = string | number | boolean | null | undefined;

export type RequestOptions = Omit<RequestInit, "body" | "headers"> & {
  body?: BodyInit | Record<string, unknown>;
  headers?: HeadersInit;
  query?: Record<string, QueryValue>;
};

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function isApiError(error: unknown): error is ApiError {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    error.name === "ApiError" &&
    "status" in error &&
    typeof error.status === "number"
  );
}

const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1";

export function createUrl(path: string, query?: RequestOptions["query"]): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = new URL(`${apiBaseUrl}${normalizedPath}`, "http://knowledgeos.local");

  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null) {
      url.searchParams.set(key, String(value));
    }
  }

  return apiBaseUrl.startsWith("http") ? url.toString() : `${url.pathname}${url.search}`;
}

function isJsonBody(body: RequestOptions["body"]): body is Record<string, unknown> {
  return Boolean(body) && typeof body === "object" && !(body instanceof FormData) && !(body instanceof URLSearchParams) && !(body instanceof Blob);
}

export async function readResponseBody(response: Response): Promise<unknown> {
  if (response.status === 204) {
    return undefined;
  }

  const contentType = response.headers.get("content-type") ?? "";
  return contentType.includes("application/json") ? response.json() : response.text();
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, headers, query, ...init } = options;
  const requestHeaders = new Headers(headers);
  let requestBody: BodyInit | undefined;

  if (isJsonBody(body)) {
    requestHeaders.set("Content-Type", "application/json");
    requestBody = JSON.stringify(body);
  } else {
    requestBody = body;
  }

  const response = await fetch(createUrl(path, query), {
    ...init,
    body: requestBody,
    headers: requestHeaders,
    credentials: "include",
  });
  const payload = await readResponseBody(response);

  if (!response.ok) {
    const detail = typeof payload === "object" && payload !== null && "detail" in payload ? payload.detail : payload;
    const detailMessage = typeof detail === "string" ? detail : null;
    const bodyMessage =
      typeof payload === "object" && payload !== null && "message" in payload && typeof payload.message === "string"
        ? payload.message
        : null;
    const message = detailMessage ?? bodyMessage ?? `Request failed with status ${response.status}`;
    throw new ApiError(message, response.status, detail);
  }

  return payload as T;
}
