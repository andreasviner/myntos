/**
 * Safe browser Storage accessors that tolerate private-mode Safari and
 * locked-down browsers where accessing `window.localStorage` or
 * `window.sessionStorage` throws a SecurityError.
 */

export function safeLocalStorage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function safeSessionStorage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage;
  } catch {
    return null;
  }
}
