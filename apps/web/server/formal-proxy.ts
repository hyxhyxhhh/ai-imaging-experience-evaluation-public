import { randomUUID } from 'node:crypto'
import { request as requestHttp } from 'node:http'
import type { IncomingHttpHeaders, IncomingMessage, ServerResponse } from 'node:http'

import type { Plugin } from 'vite'

const ALLOWED_METHODS = new Set(['GET', 'PATCH', 'POST'])
const UUID_PATH = '[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
const ALLOWED_PATHS = [
  /^\/api\/v1\/health\/(?:live|ready)$/,
  /^\/api\/v1\/(?:me|system\/status|conversations)$/,
  new RegExp(`^/api/v1/conversations/${UUID_PATH}$`, 'i'),
  new RegExp(`^/api/v1/conversations/${UUID_PATH}/(?:messages|events)$`, 'i'),
  new RegExp(`^/api/v1/message-commands/${UUID_PATH}$`, 'i'),
  new RegExp(`^/api/v1/scoring-results/${UUID_PATH}$`, 'i'),
]
const FORWARDED_REQUEST_HEADERS = new Set([
  'accept',
  'accept-language',
  'cache-control',
  'content-length',
  'content-type',
  'idempotency-key',
  'last-event-id',
  'x-request-id',
])
const FORWARDED_RESPONSE_HEADERS = new Set([
  'cache-control',
  'content-length',
  'content-type',
  'x-request-id',
])

export interface FormalProxyOptions {
  authToken: string
  targetPort: number
  requestTimeoutMs?: number
}

export function formalProxyPlugin(environment: NodeJS.ProcessEnv = process.env): Plugin {
  const targetPort = parseTargetPort(environment.FORMAL_API_PORT)
  const authToken = environment.LOCAL_MVP_AUTH_TOKEN ?? ''
  const handle = createFormalProxyHandler({ authToken, targetPort })

  return {
    name: 'formal-loopback-proxy',
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const pathname = safePathname(request.url)
        if (pathname === null || !pathname.startsWith('/api/')) {
          next()
          return
        }
        void handle(request, response)
      })
    },
  }
}

export function createFormalProxyHandler(options: FormalProxyOptions) {
  const timeoutMs = options.requestTimeoutMs ?? 30_000

  return async (incoming: IncomingMessage, outgoing: ServerResponse): Promise<void> => {
    const requestId = randomUUID()
    const method = incoming.method?.toUpperCase() ?? ''
    const parsed = safeRequestUrl(incoming.url)
    if (parsed === null || !isAllowedPath(parsed.pathname)) {
      sendError(outgoing, 404, 'PROXY_ROUTE_DENIED', '请求的 API 路径不可用。', requestId)
      return
    }
    if (!ALLOWED_METHODS.has(method)) {
      sendError(outgoing, 405, 'PROXY_METHOD_DENIED', '请求方法不可用。', requestId)
      return
    }
    if (!isValidServerToken(options.authToken)) {
      sendError(outgoing, 503, 'WEB_PROXY_NOT_CONFIGURED', 'Web 服务尚未完成安全配置。', requestId)
      return
    }
    if (!Number.isSafeInteger(options.targetPort) || options.targetPort < 1 || options.targetPort > 65_535) {
      sendError(outgoing, 503, 'WEB_PROXY_TARGET_INVALID', '正式 API 代理目标无效。', requestId)
      return
    }

    await new Promise<void>((resolve) => {
      const headers = sanitizeRequestHeaders(incoming.headers)
      headers.authorization = `Bearer ${options.authToken}`
      headers.host = `127.0.0.1:${options.targetPort}`

      const upstream = requestHttp(
        {
          host: '127.0.0.1',
          port: options.targetPort,
          method,
          path: `${parsed.pathname}${parsed.search}`,
          headers,
          timeout: timeoutMs,
        },
        (upstreamResponse) => {
          outgoing.statusCode = upstreamResponse.statusCode ?? 502
          copyResponseHeaders(upstreamResponse.headers, outgoing)
          upstreamResponse.pipe(outgoing)
          upstreamResponse.once('end', resolve)
        },
      )

      upstream.once('timeout', () => {
        upstream.destroy(new Error('upstream timeout'))
      })
      upstream.once('error', () => {
        if (!outgoing.headersSent) {
          sendError(
            outgoing,
            502,
            'FORMAL_API_UNAVAILABLE',
            '正式 API 暂时不可用。',
            requestId,
          )
        } else {
          outgoing.destroy()
        }
        resolve()
      })
      incoming.once('aborted', () => upstream.destroy())
      incoming.pipe(upstream)
    })
  }
}

function parseTargetPort(rawPort: string | undefined): number {
  const value = rawPort ?? '8000'
  if (!/^\d{1,5}$/.test(value)) return 0
  const port = Number(value)
  return Number.isSafeInteger(port) && port >= 1 && port <= 65_535 ? port : 0
}

function safePathname(rawUrl: string | undefined): string | null {
  return safeRequestUrl(rawUrl)?.pathname ?? null
}

function safeRequestUrl(rawUrl: string | undefined): URL | null {
  if (rawUrl === undefined || rawUrl.startsWith('//')) return null
  try {
    return new URL(rawUrl, 'http://127.0.0.1')
  } catch {
    return null
  }
}

function isAllowedPath(pathname: string): boolean {
  return ALLOWED_PATHS.some((pattern) => pattern.test(pathname))
}

function isValidServerToken(token: string): boolean {
  return token.length >= 32 && token.length <= 512 && !/[\r\n]/.test(token)
}

function sanitizeRequestHeaders(headers: IncomingHttpHeaders): Record<string, string | string[]> {
  const safe: Record<string, string | string[]> = {}
  for (const [name, value] of Object.entries(headers)) {
    if (!FORWARDED_REQUEST_HEADERS.has(name.toLowerCase()) || value === undefined) continue
    safe[name.toLowerCase()] = value
  }
  return safe
}

function copyResponseHeaders(headers: IncomingHttpHeaders, response: ServerResponse): void {
  for (const [name, value] of Object.entries(headers)) {
    if (!FORWARDED_RESPONSE_HEADERS.has(name.toLowerCase()) || value === undefined) continue
    response.setHeader(name, value)
  }
}

function sendError(
  response: ServerResponse,
  statusCode: number,
  code: string,
  message: string,
  requestId: string,
): void {
  const body = JSON.stringify({
    error: { code, message, details: {}, retryable: statusCode >= 500, requestId },
  })
  response.statusCode = statusCode
  response.setHeader('Content-Type', 'application/json; charset=utf-8')
  response.setHeader('Cache-Control', 'no-store')
  response.setHeader('X-Request-ID', requestId)
  response.end(body)
}
