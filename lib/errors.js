export class OrchestrationError extends Error {
  constructor(code, message, details = {}) {
    super(message)
    this.name = 'OrchestrationError'
    this.code = code
    this.details = details
  }
}

export function fail(code, message, details = {}) {
  throw new OrchestrationError(code, message, details)
}

export function errorMessage(error) {
  return error instanceof Error ? error.message : String(error)
}

export function errorCode(error) {
  return error && typeof error === 'object' && 'code' in error
    ? String(error.code)
    : undefined
}
