const REQUEST_TIMEOUT_ERROR_MESSAGE = 'Превышено время ожидания ответа сервера.'

export function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === 'AbortError') ||
    (error instanceof Error && error.name === 'AbortError')
  )
}

export async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController()
  let timedOut = false
  const timer = window.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  try {
    try {
      return await fetch(url, {
        ...init,
        signal: controller.signal,
      })
    } catch (error) {
      if (timedOut && isAbortError(error)) {
        throw new Error(REQUEST_TIMEOUT_ERROR_MESSAGE)
      }
      throw error
    }
  } finally {
    window.clearTimeout(timer)
  }
}

export async function extractApiErrorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const data = (await response.json()) as { detail?: unknown; message?: unknown }
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail
    }
    if (typeof data.message === 'string' && data.message.trim()) {
      return data.message
    }
  } catch {
    // ignore JSON parse errors and return fallback
  }
  return fallback
}
