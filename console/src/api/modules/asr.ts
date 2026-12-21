import { request } from "../request";
import type { AsrTranscriptRequest, AsrTranscriptResponse } from "../types/asr";

export const asrApi = {
  transcriptAudio: (data: AsrTranscriptRequest) =>
    request<AsrTranscriptResponse>("/asr/transcript", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  transcriptAudioFile: (file: File, language = "zh", enableVad = true) => {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("language", language);
    formData.append("enable_vad", String(enableVad));

    return request<AsrTranscriptResponse>("/asr/transcript-file", {
      method: "POST",
      body: formData,
    });
  },
};
