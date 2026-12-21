import { useState, useRef, useCallback } from "react";
import { Button, message } from "antd";
import { AudioOutlined, LoadingOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import api from "../../api";
import styles from "./index.module.less";

interface VoiceInputProps {
  onTranscript?: (text: string) => void;
  disabled?: boolean;
  value?: string;
  onChange?: (value: string) => void;
}

export default function VoiceInput({ onTranscript, disabled, value, onChange }: VoiceInputProps) {
  const { t } = useTranslation();
  const [isRecording, setIsRecording] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);

  const startRecording = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mediaRecorder = new MediaRecorder(stream, {
        mimeType: "audio/webm",
      });

      audioChunksRef.current = [];

      mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };

      mediaRecorder.onstop = async () => {
        const audioBlob = new Blob(audioChunksRef.current, { type: "audio/webm" });
        stream.getTracks().forEach((track) => track.stop());

        // 转换为PCM格式并发送到后端
        await processAudio(audioBlob);
      };

      mediaRecorder.start();
      mediaRecorderRef.current = mediaRecorder;
      setIsRecording(true);
      message.info(t("voiceInput.recording", "正在录音..."));
    } catch (error) {
      console.error("Failed to start recording:", error);
      message.error(
        t(
          "voiceInput.microphoneError",
          "无法访问麦克风，请检查浏览器权限"
        )
      );
    }
  }, [t]);

  const stopRecording = useCallback(() => {
    if (mediaRecorderRef.current && isRecording) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      setIsProcessing(true);
    }
  }, [isRecording]);

  const processAudio = useCallback(async (audioBlob: Blob) => {
    try {
      // 将WebM音频转换为PCM格式
      const audioContext = new AudioContext({ sampleRate: 16000 });
      const arrayBuffer = await audioBlob.arrayBuffer();
      const audioBuffer = await audioContext.decodeAudioData(arrayBuffer);

      // 获取PCM数据
      const pcmData = audioBuffer.getChannelData(0);
      const pcm16 = new Int16Array(pcmData.length);
      for (let i = 0; i < pcmData.length; i++) {
        const s = Math.max(-1, Math.min(1, pcmData[i]));
        pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }

      // 转换为base64
      const pcmBytes = new Uint8Array(pcm16.buffer);
      const base64Audio = btoa(
        String.fromCharCode.apply(null, Array.from(pcmBytes))
      );

      // 发送到后端进行ASR
      const response = await api.transcriptAudio({
        audio_base64: base64Audio,
        language: "zh",
        enable_vad: true,
      });

      if (response.success && response.transcript) {
        // 如果提供了onChange，则将识别的文本追加到当前值
        if (onChange) {
          const newValue = value ? `${value} ${response.transcript}` : response.transcript;
          onChange(newValue);
        }
        // 如果提供了onTranscript回调，也调用它
        if (onTranscript) {
          onTranscript(response.transcript);
        }
        message.success(
          t("voiceInput.transcriptSuccess", "语音识别成功")
        );
      } else {
        throw new Error(response.error || "Transcript failed");
      }
    } catch (error) {
      console.error("Failed to process audio:", error);
      message.error(
        t(
          "voiceInput.transcriptError",
          "语音识别失败，请重试"
        )
      );
    } finally {
      setIsProcessing(false);
    }
  }, [t, onChange, value, onTranscript]);

  const handleClick = () => {
    if (isRecording) {
      stopRecording();
    } else {
      startRecording();
    }
  };

  return (
    <Button
      type={isRecording ? "primary" : "default"}
      icon={
        isProcessing ? (
          <LoadingOutlined />
        ) : (
          <AudioOutlined />
        )
      }
      onClick={handleClick}
      disabled={disabled || isProcessing}
      className={styles.voiceInputButton}
      danger={isRecording}
      title={
        isRecording
          ? t("voiceInput.stopRecording", "点击停止录音")
          : t("voiceInput.startRecording", "点击开始录音")
      }
    />
  );
}
