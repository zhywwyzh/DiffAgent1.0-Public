import { request } from "../request";
import type {
  CreateFlightSessionRequest,
  CurrentCameraVqaResponse,
  FlightMediaPanelData,
  FlightSession,
  FlightTopicInfo,
} from "../types/flight";

export const flightApi = {
  getTopics: () => request<FlightTopicInfo>("/flight/topics"),

  getChatFlightSession: (chatId: string) =>
    request<FlightSession | null>(
      `/flight/chats/${encodeURIComponent(chatId)}/session`,
    ),

  getChatMediaPanel: (chatId: string) =>
    request<FlightMediaPanelData>(
      `/flight/chats/${encodeURIComponent(chatId)}/media-panel`,
    ),

  getChatManualRecording: (chatId: string) =>
    request<FlightMediaPanelData["video"]>(
      `/flight/chats/${encodeURIComponent(chatId)}/manual-recording`,
    ),

  startChatManualRecording: (
    chatId: string,
    payload?: { summary_instruction?: string },
  ) =>
    request<FlightMediaPanelData["video"]>(
      `/flight/chats/${encodeURIComponent(chatId)}/manual-recording/start`,
      {
        method: "POST",
        body: JSON.stringify(payload || {}),
      },
    ),

  stopChatManualRecording: (chatId: string) =>
    request<FlightMediaPanelData["video"]>(
      `/flight/chats/${encodeURIComponent(chatId)}/manual-recording/stop`,
      {
        method: "POST",
      },
    ),

    askCurrentCameraVqa: (chatId: string, question: string, language?: string) =>
    request<CurrentCameraVqaResponse>(
      `/flight/chats/${encodeURIComponent(chatId)}/vqa/current-camera`,
      {
        method: "POST",
        body: JSON.stringify({ question, language }),
      },
    ),

  createChatFlightSession: (chatId: string, payload: CreateFlightSessionRequest) =>
    request<FlightSession>(`/flight/chats/${encodeURIComponent(chatId)}/session`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  approveChatFlightSession: (chatId: string) =>
    request<FlightSession>(
      `/flight/chats/${encodeURIComponent(chatId)}/session/approve`,
      {
        method: "POST",
      },
    ),

  cancelChatFlightSession: (chatId: string) =>
    request<FlightSession>(
      `/flight/chats/${encodeURIComponent(chatId)}/session/cancel`,
      {
        method: "POST",
      },
    ),
};
