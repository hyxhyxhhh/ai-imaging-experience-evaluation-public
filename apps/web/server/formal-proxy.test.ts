// @vitest-environment node

import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import type { AddressInfo } from 'node:net'

import { afterEach, expect, test, vi } from 'vitest'

import { createFormalProxyHandler } from './formal-proxy'

const servers: Array<ReturnType<typeof createServer>> = []

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => new Promise<void>((resolve) => {
    server.close(() => resolve())
  })))
})

test('proxy injects its bearer and strips browser identity headers', async () => {
  const seen = vi.fn((request: IncomingMessage, response: ServerResponse) => {
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({
      authorization: request.headers.authorization,
      cookie: request.headers.cookie ?? null,
      tenant: request.headers['x-tenant-id'] ?? null,
      idempotencyKey: request.headers['idempotency-key'] ?? null,
    }))
  })
  const upstreamPort = await listen(createServer(seen))
  const proxyPort = await listen(createServer(createFormalProxyHandler({
    authToken: 'server-owned-token-with-at-least-32-characters',
    targetPort: upstreamPort,
  })))

  const response = await fetch(`http://127.0.0.1:${proxyPort}/api/v1/conversations`, {
    headers: {
      Authorization: 'Bearer browser-controlled-token',
      Cookie: 'session=browser-controlled',
      'Idempotency-Key': 'message-command-001',
      'X-Tenant-ID': 'browser-tenant',
    },
  })

  expect(response.status).toBe(200)
  expect(await response.json()).toEqual({
    authorization: 'Bearer server-owned-token-with-at-least-32-characters',
    cookie: null,
    tenant: null,
    idempotencyKey: 'message-command-001',
  })
})

test('missing token fails closed without reaching upstream', async () => {
  const upstream = vi.fn((_request: IncomingMessage, response: ServerResponse) => response.end())
  const upstreamPort = await listen(createServer(upstream))
  const proxyPort = await listen(createServer(createFormalProxyHandler({
    authToken: '',
    targetPort: upstreamPort,
  })))

  const response = await fetch(`http://127.0.0.1:${proxyPort}/api/v1/health/ready`)
  const payload = await response.json() as { error: { code: string } }

  expect(response.status).toBe(503)
  expect(payload.error.code).toBe('WEB_PROXY_NOT_CONFIGURED')
  expect(upstream).not.toHaveBeenCalled()
})

test('proxy rejects tool and arbitrary routes at the browser boundary', async () => {
  const upstream = vi.fn((_request: IncomingMessage, response: ServerResponse) => response.end())
  const upstreamPort = await listen(createServer(upstream))
  const proxyPort = await listen(createServer(createFormalProxyHandler({
    authToken: 'server-owned-token-with-at-least-32-characters',
    targetPort: upstreamPort,
  })))

  const [tool, arbitrary] = await Promise.all([
    fetch(`http://127.0.0.1:${proxyPort}/api/v1/dify-tools/context_read`, { method: 'POST' }),
    fetch(`http://127.0.0.1:${proxyPort}/api/v1/admin/secrets`),
  ])

  expect(tool.status).toBe(404)
  expect(arbitrary.status).toBe(404)
  expect(upstream).not.toHaveBeenCalled()
})

test('proxy allows only a UUID-shaped scoring result read', async () => {
  const upstream = vi.fn((_request: IncomingMessage, response: ServerResponse) => {
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({ result: { scoreSemantics: 'base_tier_only' } }))
  })
  const upstreamPort = await listen(createServer(upstream))
  const proxyPort = await listen(createServer(createFormalProxyHandler({
    authToken: 'server-owned-token-with-at-least-32-characters',
    targetPort: upstreamPort,
  })))
  const valid = await fetch(
    `http://127.0.0.1:${proxyPort}/api/v1/scoring-results/00000000-0000-4000-8000-000000000001`,
  )
  const invalid = await fetch(
    `http://127.0.0.1:${proxyPort}/api/v1/scoring-results/not-a-uuid`,
  )

  expect(valid.status).toBe(200)
  expect(invalid.status).toBe(404)
  expect(upstream).toHaveBeenCalledTimes(1)
})

test('SSE response and Last-Event-ID pass through without buffering metadata loss', async () => {
  const seenLastEventId = vi.fn()
  const upstreamPort = await listen(createServer((request, response) => {
    seenLastEventId(request.headers['last-event-id'])
    response.writeHead(200, {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      'X-Request-ID': 'request-sse',
    })
    response.end('id: event-2\nevent: conversation.answer.completed\ndata: {"status":"succeeded"}\n\n')
  }))
  const proxyPort = await listen(createServer(createFormalProxyHandler({
    authToken: 'server-owned-token-with-at-least-32-characters',
    targetPort: upstreamPort,
  })))

  const response = await fetch(
    `http://127.0.0.1:${proxyPort}/api/v1/conversations/00000000-0000-4000-8000-000000000001/events`,
    { headers: { 'Last-Event-ID': '00000000-0000-4000-8000-000000000002' } },
  )

  expect(response.headers.get('content-type')).toContain('text/event-stream')
  expect(response.headers.get('x-request-id')).toBe('request-sse')
  expect(await response.text()).toContain('conversation.answer.completed')
  expect(seenLastEventId).toHaveBeenCalledWith('00000000-0000-4000-8000-000000000002')
})

async function listen(server: ReturnType<typeof createServer>): Promise<number> {
  servers.push(server)
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  return (server.address() as AddressInfo).port
}
