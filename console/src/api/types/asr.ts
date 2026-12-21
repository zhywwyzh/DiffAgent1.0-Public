export interface AsrTranscriptRequest {
  audio_base64: string;
  language?: string;
  enable_vad?: boolean;
}

export interface AsrTranscriptResponse {
  transcript: string;
  success: boolean;
  error?: string | null;
}
