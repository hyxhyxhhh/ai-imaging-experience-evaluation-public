export const queryKeys = {
  ready: ['formal', 'health', 'ready'] as const,
  me: ['formal', 'me'] as const,
  systemStatus: ['formal', 'system', 'status'] as const,
  conversations: (cursor: string | null = null, limit = 50) =>
    ['formal', 'conversations', { cursor, limit }] as const,
  conversation: (conversationId: string) =>
    ['formal', 'conversation', conversationId] as const,
  messages: (conversationId: string, cursor: string | null = null, limit = 100) =>
    ['formal', 'messages', conversationId, { cursor, limit }] as const,
  command: (commandId: string) => ['formal', 'command', commandId] as const,
  events: (conversationId: string) => ['formal', 'events', conversationId] as const,
}
