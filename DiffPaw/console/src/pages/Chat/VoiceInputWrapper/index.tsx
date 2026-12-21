import VoiceInput from "../../../components/VoiceInput";

// 这个组件用于在AgentScope的输入框中集成语音输入按钮
export default function VoiceInputWrapper() {
  // 尝试通过DOM操作将文本插入到输入框
  const handleTranscript = (text: string) => {
    // 查找输入框元素
    const inputElement = document.querySelector(
      'textarea[placeholder*="Message"], textarea[class*="chat-anywhere-input"]'
    ) as HTMLTextAreaElement;

    if (inputElement) {
      // 获取当前值
      const currentValue = inputElement.value;
      // 追加识别的文本
      const newValue = currentValue ? `${currentValue} ${text}` : text;

      // 设置新值
      inputElement.value = newValue;

      // 触发input事件以通知React
      const event = new Event("input", { bubbles: true });
      inputElement.dispatchEvent(event);

      // 聚焦到输入框
      inputElement.focus();
    }
  };

  return <VoiceInput onTranscript={handleTranscript} />;
}
