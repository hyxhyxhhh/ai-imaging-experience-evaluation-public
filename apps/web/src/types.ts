/** Formal frontend aliases derived only from the Pydantic OpenAPI artifact. */

import type { components } from './generated/api-schema'

type Schemas = components['schemas']

export type Conversation = Schemas['ConversationV1']
export type ConversationStatus = Schemas['ConversationStatus']
export type Message = Schemas['MessageV1']
export type MessageCommandStatus = Schemas['MessageCommandStatus']
export type MessageCommandAccepted = Schemas['MessageCommandAcceptedResponse']
export type MessageCommand = Schemas['MessageCommandStatusResponse']
export type PublicEvent = Schemas['FormalPublicEvent']
export type ReadyResponse = Schemas['FormalReadyResponse']
export type SystemStatusResponse = Schemas['FormalSystemStatusResponse']
export type MeResponse = Schemas['FormalMeResponse']
export type ConversationResponse = Schemas['FormalConversationResponse']
export type ConversationListResponse = Schemas['FormalConversationListResponse']
export type MessageListResponse = Schemas['FormalMessageListResponse']
export type ErrorResponse = Schemas['FormalErrorResponse']
export type PatchConversationRequest = Schemas['FormalPatchConversationRequest']
export type SendMessageRequest = Schemas['FormalSendMessageRequest']
export type BaseTierResult = Schemas['BaseTierResultV1']
export type BaseTierResultResponse = Schemas['FormalBaseTierResultResponse']
export type RunStatusResult = Schemas['RunStatusResultV1']
export type RunStatusResultResponse = Schemas['FormalRunStatusResultResponse']
