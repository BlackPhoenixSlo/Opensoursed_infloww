export function persistJSON(key: string, value: unknown): boolean {
  if (typeof window === "undefined") return false;
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function parseJSON<T>(raw: string | null): T | null {
  try {
    return raw === null ? null : (JSON.parse(raw) as T);
  } catch {
    return null;
  }
}

export function readJSON<T>(key: string): T | null {
  if (typeof window === "undefined") return null;
  try {
    return parseJSON<T>(window.localStorage.getItem(key));
  } catch {
    return null;
  }
}
