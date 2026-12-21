import { createContext, useContext } from "react";

export type ChatRuntimeConfig = {
  planApprovalDemoMode: boolean;
};

const defaultRuntimeConfig: ChatRuntimeConfig = {
  planApprovalDemoMode: false,
};

export const ChatRuntimeConfigContext =
  createContext<ChatRuntimeConfig>(defaultRuntimeConfig);

export function useChatRuntimeConfig() {
  return useContext(ChatRuntimeConfigContext);
}
