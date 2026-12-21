import { useEffect, useRef } from "react";
import { message } from "antd";
import { useTranslation } from "react-i18next";

interface WakeWordServiceProps {
  enabled: boolean;
  onWakeWordDetected?: () => void;
}

export default function WakeWordService({
  enabled,
  onWakeWordDetected,
}: WakeWordServiceProps) {
  const { t } = useTranslation();
  const wsRef = useRef<WebSocket | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const isConnectedRef = useRef(false); 
  const lastDetectionTimeRef = useRef<number>(0);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const enabledRef = useRef(enabled);
  const detectionCooldownMs = 3000;

  useEffect(() => {
    enabledRef.current = enabled;
    if (enabled) {
      connect();
    } else {
      disconnect();
    }
    return () => {
      disconnect();
    };
  }, [enabled]);

  const stopAudioCapture = () => {
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
  };

  const disconnect = () => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    stopAudioCapture();
    if (wsRef.current) {
      wsRef.current.onclose = null; // 防止触发重连
      if (wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "stop" }));
      }
      wsRef.current.close();
      wsRef.current = null;
    }
    isConnectedRef.current = false;
  };

  const connect = () => {
    if (wsRef.current !== null) return;

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${protocol}//${window.location.host}/api/asr/kws/ws`);
    wsRef.current = ws;

    ws.onopen = () => {
      console.log("KWS WebSocket connected");
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "ready") {
          isConnectedRef.current = true;
          message.success(t("wakeWord.serviceStarted", "语音唤醒服务已启动"));
          startAudioCapture();
        } else if (data.type === "keyword_detected") {
          const now = Date.now();
          if (now - lastDetectionTimeRef.current < detectionCooldownMs) return;
          lastDetectionTimeRef.current = now;
          console.log("Wake word detected:", data.keyword);
          message.info(t("wakeWord.detected", "检测到唤醒词"));
          onWakeWordDetected?.();
        } else if (data.type === "error") {
          message.error(t("wakeWord.error", "语音唤醒错误: ") + data.message);
        }
      } catch (err) {
        console.error("KWS message parse error:", err);
      }
    };

    ws.onerror = () => {
      message.error(t("wakeWord.connectionError", "语音唤醒连接失败"));
    };

    ws.onclose = () => {
      console.log("KWS WebSocket closed");
      wsRef.current = null;
      isConnectedRef.current = false;
      stopAudioCapture();

      if (enabledRef.current) {
        reconnectTimerRef.current = setTimeout(() => {
          if (enabledRef.current) connect();
        }, 3000);
      }
    };
  };

  const startAudioCapture = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, sampleRate: 16000 },
      });
      mediaStreamRef.current = stream;

      const audioContext = new (window.AudioContext || (window as any).webkitAudioContext)({
        sampleRate: 16000,
      });
      audioContextRef.current = audioContext;

      const source = audioContext.createMediaStreamSource(stream);
      const processor = audioContext.createScriptProcessor(4096, 1, 1);
      processorRef.current = processor;

      const silentGain = audioContext.createGain();
      silentGain.gain.value = 0;
      processor.connect(silentGain);
      silentGain.connect(audioContext.destination);

      processor.onaudioprocess = (e) => {
        const inputData = e.inputBuffer.getChannelData(0);
        const pcmData = new Int16Array(inputData.length);
        for (let i = 0; i < inputData.length; i++) {
          const s = Math.max(-1, Math.min(1, inputData[i]));
          pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        const base64Audio = btoa(
          String.fromCharCode.apply(null, Array.from(new Uint8Array(pcmData.buffer)))
        );
        if (wsRef.current?.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({ type: "audio", audio: base64Audio }));
        }
      };

      source.connect(processor);
    } catch (err) {
      console.error("Failed to start audio capture:", err);
      message.error(t("wakeWord.microphoneError", "无法访问麦克风"));
    }
  };

  return null;
}
