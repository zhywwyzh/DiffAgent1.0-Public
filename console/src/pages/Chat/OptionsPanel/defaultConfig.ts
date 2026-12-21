import uavAgentIcon from "../../../assets/uav-agent-icon.png";

const defaultConfig = {
  theme: {
    colorPrimary: "#615CED",
    darkMode: false,
    prefix: "copaw",
    leftHeader: {
      logo: "",
      title: "Work with FlyAgent",
    },
  },
  sender: {
    attachments: false,
    disclaimer: "Let drones fly into thousands of households",
    allowSpeech: false,
  },
  welcome: {
    greeting: "Hello, how can I help you today?",
    description:
      "I am a helpful drone assistant that can help you with your questions.",
    avatar: uavAgentIcon,
    prompts: [
      {
        value: "让我们开启一段新的旅程吧！",
        valueEn: "Let's start a new journey!",
      },
      {
        value: "能告诉我你有哪些技能吗？",
        valueEn: "Can you tell me what skills you have?",
      },
    ],
  },
  api: {
    baseURL: "",
    token: "",
  },
} as const;

export default defaultConfig;

export type DefaultConfig = typeof defaultConfig;
