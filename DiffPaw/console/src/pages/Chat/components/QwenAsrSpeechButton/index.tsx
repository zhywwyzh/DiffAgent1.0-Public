import React, { useCallback, useEffect, useRef, useState, forwardRef, useImperativeHandle } from "react";
import { IconButton } from "@agentscope-ai/design";
import { SparkMicLine } from "@agentscope-ai/icons";
import { Tooltip, message } from "antd";
import { LoadingOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";

const MAX_RECORDING_DURATION_MS = 5 * 60 * 1000; // 5 minutes

export interface QwenAsrSpeechButtonRef {
  toggleRecording: () => void;
  isRecording: () => boolean;
  isLoading: () => boolean;
}

interface QwenAsrSpeechButtonProps {
  disabled?: boolean;
  onPartialTranscription?: (text: string) => void;
}

const SIZE = 1000;
const COUNT = 4;
const RECT_WIDTH = 140;
const RECT_RADIUS = RECT_WIDTH / 2;
const RECT_HEIGHT_MIN = 250;
const RECT_HEIGHT_MAX = 500;
const DURATION = 0.8;

const RecordingIcon: React.FC<{ className?: string }> = ({ className }) => (
  <svg
    viewBox={`0 0 ${SIZE} ${SIZE}`}
    xmlns="http://www.w3.org/2000/svg"
    className={className}
    style={{
      color: "#1890ff",
      height: "1.2em",
      width: "1.2em",
      verticalAlign: "top",
    }}
  >
    <title>Speech Recording</title>
    {Array.from({ length: COUNT }).map((_, index) => {
      const dest = (SIZE - RECT_WIDTH * COUNT) / (COUNT - 1);
      const x = index * (dest + RECT_WIDTH);
      const yMin = SIZE / 2 - RECT_HEIGHT_MIN / 2;
      const yMax = SIZE / 2 - RECT_HEIGHT_MAX / 2;
      return (
        <rect
          fill="currentColor"
          rx={RECT_RADIUS}
          ry={RECT_RADIUS}
          height={RECT_HEIGHT_MIN}
          width={RECT_WIDTH}
          x={x}
          y={yMin}
          key={index}
        >
          <animate
            attributeName="height"
            values={`${RECT_HEIGHT_MIN}; ${RECT_HEIGHT_MAX}; ${RECT_HEIGHT_MIN}`}
            keyTimes="0; 0.5; 1"
            dur={`${DURATION}s`}
            begin={`${(DURATION / COUNT) * index}s`}
            repeatCount="indefinite"
          />
          <animate
            attributeName="y"
            values={`${yMin}; ${yMax}; ${yMin}`}
            keyTimes="0; 0.5; 1"
            dur={`${DURATION}s`}
            begin={`${(DURATION / COUNT) * index}s`}
            repeatCount="indefinite"
          />
        </rect>
      );
    })}
  </svg>
);

const QwenAsrSpeechButton = forwardRef<
  QwenAsrSpeechButtonRef,
  QwenAsrSpeechButtonProps
>(({ disabled, onPartialTranscription }, ref) => {
  const { t } = useTranslation();
  const [recording, setRecording] = useState(false);
  const [loading, setLoading] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const internalRecordingRef = useRef(false);
  const recordingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const accumulatedTextRef = useRef<string>("");
  const currentPartialTextRef = useRef<string>("");
  const initialInputValueRef = useRef<string>("");
  const lastTranscriptionTimeRef = useRef<number>(0);
  const autoStopTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const autoStopDelayMs = 5000; // 5秒无识别结果自动停止

  useEffect(() => {
    return () => {
      if (autoStopTimerRef.current) clearTimeout(autoStopTimerRef.current);
      if (recordingTimerRef.current) clearTimeout(recordingTimerRef.current);
    };
  }, []);

  const stopRecording = useCallback(() => {
    if (!internalRecordingRef.current) return;

    internalRecordingRef.current = false;
    setRecording(false);

    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }

    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }

    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }

    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "stop" }));
      wsRef.current.close();
      wsRef.current = null;
    }

    if (recordingTimerRef.current) {
      clearTimeout(recordingTimerRef.current);
      recordingTimerRef.current = null;
    }

    if (autoStopTimerRef.current) {
      clearTimeout(autoStopTimerRef.current);
      autoStopTimerRef.current = null;
    }

    console.log("Final accumulated text:", accumulatedTextRef.current);
    accumulatedTextRef.current = "";
    currentPartialTextRef.current = "";
    initialInputValueRef.current = "";
    lastTranscriptionTimeRef.current = 0;
  }, []);

  const startRecording = useCallback(async () => {
    if (internalRecordingRef.current || loading) return;

    try {
      setLoading(true);
      accumulatedTextRef.current = "";
      currentPartialTextRef.current = "";

      // Save initial input value
      const senderContainer = document.querySelector('[class*="sender"]');
      const textarea = senderContainer?.querySelector("textarea") as HTMLTextAreaElement | null;
      if (textarea) {
        initialInputValueRef.current = textarea.value || "";
      }

      // Connect WebSocket
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${protocol}//${window.location.host}/api/asr/ws`);
      wsRef.current = ws;

      await new Promise<void>((resolve, reject) => {
        const timeout = setTimeout(() => {
          reject(new Error(t("chat.speech.connectionTimeout", "连接超时")));
        }, 10000);

        ws.onopen = () => {
          clearTimeout(timeout);
        };

        ws.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data);
            console.log("WebSocket message:", data);

            if (data.type === "ready") {
              clearTimeout(timeout);
              resolve();
            } else if (data.type === "partial_text") {
              if (data.text) {
                currentPartialTextRef.current = data.text;
                lastTranscriptionTimeRef.current = Date.now();

                // 重置自动停止计时器
                if (autoStopTimerRef.current) {
                  clearTimeout(autoStopTimerRef.current);
                }
                autoStopTimerRef.current = setTimeout(() => {
                  console.log("No transcription for 5 seconds, auto-stopping");
                  stopRecording();
                }, autoStopDelayMs);

                console.log(`[${new Date().toISOString()}] Partial text:`, data.text);
                if (onPartialTranscription) {
                  const displayText = initialInputValueRef.current + accumulatedTextRef.current + data.text;
                  onPartialTranscription(displayText);
                }
              }
            } else if (data.type === "final_text") {
              if (data.text) {
                lastTranscriptionTimeRef.current = Date.now();

                // 重置自动停止计时器
                if (autoStopTimerRef.current) {
                  clearTimeout(autoStopTimerRef.current);
                }
                autoStopTimerRef.current = setTimeout(() => {
                  console.log("No transcription for 5 seconds, auto-stopping");
                  stopRecording();
                }, autoStopDelayMs);

                if (accumulatedTextRef.current && !accumulatedTextRef.current.endsWith(" ")) {
                  accumulatedTextRef.current += " ";
                }
                accumulatedTextRef.current += data.text;
                currentPartialTextRef.current = "";
                console.log("Final text:", data.text);
                console.log("Accumulated text:", accumulatedTextRef.current);
                if (onPartialTranscription) {
                  const displayText = initialInputValueRef.current + accumulatedTextRef.current;
                  onPartialTranscription(displayText);
                }
              }
            }
          } catch (err) {
            console.error("WebSocket message parse error:", err);
          }
        };

        ws.onerror = (error) => {
          clearTimeout(timeout);
          reject(error);
        };

        ws.onclose = () => {
          if (internalRecordingRef.current) {
            stopRecording();
          }
        };
      });

      // Get microphone access
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
        },
      });
      mediaStreamRef.current = stream;

      const audioContext = new (window.AudioContext || (window as any).webkitAudioContext)({
        sampleRate: 16000,
      });
      audioContextRef.current = audioContext;

      const source = audioContext.createMediaStreamSource(stream);
      const processor = audioContext.createScriptProcessor(4096, 1, 1);
      processorRef.current = processor;

      processor.onaudioprocess = (e) => {
        if (!internalRecordingRef.current) return;

        const inputData = e.inputBuffer.getChannelData(0);
        const pcmData = new Int16Array(inputData.length);

        for (let i = 0; i < inputData.length; i++) {
          const s = Math.max(-1, Math.min(1, inputData[i]));
          pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }

        const base64Audio = btoa(
          String.fromCharCode.apply(null, Array.from(new Uint8Array(pcmData.buffer)))
        );

        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(
            JSON.stringify({
              type: "audio",
              audio: base64Audio,
            })
          );
        }
      };

      source.connect(processor);
      processor.connect(audioContext.destination);

      internalRecordingRef.current = true;
      setRecording(true);
      setLoading(false);

      // 启动自动停止计时器
      lastTranscriptionTimeRef.current = Date.now();
      autoStopTimerRef.current = setTimeout(() => {
        console.log("No transcription for 5 seconds, auto-stopping");
        stopRecording();
      }, autoStopDelayMs);

      // Auto-stop after max duration
      recordingTimerRef.current = setTimeout(() => {
        if (internalRecordingRef.current) {
          message.warning(
            t("chat.speech.recordingTooLong", {
              limit: MAX_RECORDING_DURATION_MS / 1000,
              defaultValue: "录音时间过长，已自动停止",
            })
          );
          stopRecording();
        }
      }, MAX_RECORDING_DURATION_MS);
    } catch (err) {
      console.error("Recording start error:", err);
      message.error(t("chat.speech.microphoneError", "无法访问麦克风"));
      setLoading(false);
      stopRecording();
    }
  }, [loading, stopRecording, t]);

  const toggleRecording = useCallback(() => {
    if (loading) return;
    if (internalRecordingRef.current) {
      stopRecording();
    } else {
      startRecording();
    }
  }, [loading, startRecording, stopRecording]);

  useImperativeHandle(
    ref,
    () => ({
      toggleRecording,
      isRecording: () => internalRecordingRef.current,
      isLoading: () => loading,
    }),
    [toggleRecording, loading]
  );

  const isDisabled = disabled || loading;

  return (
    <Tooltip
      title={
        loading
          ? t("chat.speech.connecting", "正在连接...")
          : recording
          ? t("chat.speech.stopRecording", "停止录音")
          : t("chat.speech.startRecording", "开始录音")
      }
      mouseEnterDelay={0.5}
    >
      <IconButton
        bordered={false}
        icon={
          loading ? (
            <LoadingOutlined style={{ fontSize: "1.2em" }} />
          ) : recording ? (
            <RecordingIcon />
          ) : (
            <SparkMicLine />
          )
        }
        onClick={toggleRecording}
        disabled={isDisabled}
        style={{
          color: recording || loading ? "#1890ff" : undefined,
        }}
      />
    </Tooltip>
  );
});

QwenAsrSpeechButton.displayName = "QwenAsrSpeechButton";

export default QwenAsrSpeechButton;
