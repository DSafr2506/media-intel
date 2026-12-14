let csrf = "";
export const setCsrf = (value: string) => {
  csrf = value;
};
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function request<T>(
  path: string,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
  timeout = 15000,
  selection?: { token: string; rows: number[] },
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch("/api/" + path, {
      method,
      credentials: "same-origin",
      signal: controller.signal,
      headers: {
        ...(body !== undefined ? { "Content-Type": body instanceof Blob ? "application/octet-stream" : "application/json" } : {}),
        ...(selection ? { "If-Match": selection.token, "X-Selected-Rows": selection.rows.join(",") } : {}),
        "X-CSRF-Token": csrf,
      },
      ...(body === undefined ? {} : { body: body instanceof Blob ? body : JSON.stringify(body) }),
    });
    const value = await response.json().catch(() => null);
    if (!response.ok) {
      const message =
        typeof value?.detail === "string"
          ? value.detail
          : response.status === 422
            ? "Проверьте заполненные поля"
            : "Не удалось выполнить запрос";
      throw new ApiError(message, response.status);
    }
    return value as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new Error("Сервер недоступен. Проверьте соединение и повторите.");
  } finally {
    clearTimeout(timer);
  }
}
