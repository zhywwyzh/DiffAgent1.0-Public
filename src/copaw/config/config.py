# -*- coding: utf-8 -*-
import os
from typing import Optional, Union, Dict, List, Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator

from ..constant import (
    HEARTBEAT_DEFAULT_EVERY,
    HEARTBEAT_DEFAULT_TARGET,
)


def _load_local_env_values() -> Dict[str, str]:
    """Load KEY=VALUE pairs from the nearest .env file without extra deps."""
    values: Dict[str, str] = {}
    current = os.path.dirname(os.path.abspath(__file__))
    while True:
        candidate = os.path.join(current, ".env")
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k and k not in values:
                            values[k] = v
            except OSError:
                pass
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return values


def get_local_env(key: str, default: str = "") -> str:
    """Read a secret from environment variables, falling back to local .env."""
    return os.environ.get(key) or _load_local_env_values().get(key, default)


class BaseChannelConfig(BaseModel):
    """Base for channel config (read from config.json, no env)."""

    enabled: bool = False
    bot_prefix: str = ""
    filter_tool_messages: bool = False
    filter_thinking: bool = False


class IMessageChannelConfig(BaseChannelConfig):
    db_path: str = "~/Library/Messages/chat.db"
    poll_sec: float = 1.0
    media_dir: str = "~/.copaw/media"
    max_decoded_size: int = (
        10 * 1024 * 1024
    )  # 10MB default limit for Base64 data


class DiscordConfig(BaseChannelConfig):
    bot_token: str = ""
    http_proxy: str = ""
    http_proxy_auth: str = ""


class DingTalkConfig(BaseChannelConfig):
    """DingTalk: client_id, client_secret; media_dir for received media.

    Security / allowlist:
        dm_policy    - "open" (default) or "allowlist" for direct messages
        group_policy - "open" (default) or "allowlist" for group messages
        allow_from   - list of sender IDs allowed when policy is "allowlist"
    """

    client_id: str = ""
    client_secret: str = ""
    media_dir: str = "~/.copaw/media"
    dm_policy: Literal["open", "allowlist"] = "open"
    group_policy: Literal["open", "allowlist"] = "open"
    allow_from: List[str] = Field(default_factory=list)


class FeishuConfig(BaseChannelConfig):
    """Feishu/Lark channel: app_id, app_secret; optional encrypt_key,
    verification_token for event handler. media_dir for received media.
    """

    app_id: str = ""
    app_secret: str = ""
    encrypt_key: str = ""
    verification_token: str = ""
    media_dir: str = "~/.copaw/media"


class QQConfig(BaseChannelConfig):
    app_id: str = ""
    client_secret: str = ""
    markdown_enabled: bool = True


class TelegramConfig(BaseChannelConfig):
    """Telegram channel: bot_token from BotFather; optional proxy."""

    bot_token: str = ""
    http_proxy: str = ""
    http_proxy_auth: str = ""
    show_typing: Optional[bool] = None


class ConsoleConfig(BaseChannelConfig):
    """Console channel: prints agent responses to stdout."""

    enabled: bool = True


class VoiceChannelConfig(BaseChannelConfig):
    """Voice channel: Twilio ConversationRelay + Cloudflare Tunnel."""

    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    phone_number: str = ""
    phone_number_sid: str = ""
    tts_provider: str = "google"
    tts_voice: str = "en-US-Journey-D"
    stt_provider: str = "deepgram"
    language: str = "en-US"
    welcome_greeting: str = "Hi! This is CoPaw. How can I help you?"


class ChannelConfig(BaseModel):
    """Built-in channel configs; extra keys allowed for plugin channels."""

    model_config = ConfigDict(extra="allow")

    imessage: IMessageChannelConfig = IMessageChannelConfig()
    discord: DiscordConfig = DiscordConfig()
    dingtalk: DingTalkConfig = DingTalkConfig()
    feishu: FeishuConfig = FeishuConfig()
    qq: QQConfig = QQConfig()
    telegram: TelegramConfig = TelegramConfig()
    console: ConsoleConfig = ConsoleConfig()
    voice: VoiceChannelConfig = VoiceChannelConfig()


class LastApiConfig(BaseModel):
    host: Optional[str] = None
    port: Optional[int] = None


class ActiveHoursConfig(BaseModel):
    """Optional active window for heartbeat (e.g. 08:00–22:00)."""

    start: str = "08:00"
    end: str = "22:00"


class HeartbeatConfig(BaseModel):
    """Heartbeat: run agent with HEARTBEAT.md as query at interval."""

    model_config = {"populate_by_name": True}

    enabled: bool = Field(default=False, description="Whether heartbeat is on")
    every: str = Field(default=HEARTBEAT_DEFAULT_EVERY)
    target: str = Field(default=HEARTBEAT_DEFAULT_TARGET)
    active_hours: Optional[ActiveHoursConfig] = Field(
        default=None,
        alias="activeHours",
    )


class AgentsDefaultsConfig(BaseModel):
    heartbeat: Optional[HeartbeatConfig] = None


class AgentsRunningConfig(BaseModel):
    """Agent runtime behavior configuration."""

    interaction_mode: Literal["direct", "plan_confirm"] = Field(
        default="direct",
        description=(
            "Conversation interaction mode. "
            "'direct' executes immediately; "
            "'plan_confirm' asks for plan approval first."
        ),
    )
    plan_confirm_channels: List[str] = Field(
        default_factory=lambda: ["console"],
        description=(
            "Channels where plan_confirm mode is enabled. "
            "Ignored when interaction_mode is 'direct'."
        ),
    )
    plan_max_steps: int = Field(
        default=20,
        ge=1,
        le=30,
        description="Maximum number of steps returned by the planner.",
    )
    plan_review_enabled: bool = Field(
        default=False,
        description=(
            "Whether plan_confirm mode performs the extra plan review pass "
            "after the initial draft is generated."
        ),
    )
    enable_safe_reasoning: bool = Field(
        default=True,
        description=(
            "Whether to use safe reasoning preview (Qwen3.5-Flash) instead of "
            "showing the raw planning model's reasoning. Requires DASHSCOPE_API_KEY."
        ),
    )
    max_iters: int = Field(
        default=50,
        ge=1,
        description=(
            "Maximum number of reasoning-acting iterations for ReAct agent"
        ),
    )
    max_input_length: int = Field(
        default=128 * 1024,  # 128K = 131072 tokens
        ge=1000,
        description=(
            "Maximum input length (tokens) for the model context window"
        ),
    )


class AgentsConfig(BaseModel):
    defaults: AgentsDefaultsConfig = Field(
        default_factory=AgentsDefaultsConfig,
    )
    running: AgentsRunningConfig = Field(
        default_factory=AgentsRunningConfig,
    )
    language: str = Field(
        default="zh",
        description="Language for agent MD files (en/zh)",
    )
    installed_md_files_language: Optional[str] = Field(
        default=None,
        description="Language of currently installed md files",
    )


class RuntimeContextConfig(BaseModel):
    """Runtime context configuration for transient prompt metadata."""

    battery_voltage: Optional[float] = Field(
        default=21.0,
        gt=0,
        description=(
            "Fallback UAV battery voltage in V when runtime-context "
            "battery cannot be read from ROS or environment."
        ),
    )


class LastDispatchConfig(BaseModel):
    """Last channel/user/session that received a user-originated reply."""

    channel: str = ""
    user_id: str = ""
    session_id: str = ""


class MCPClientConfig(BaseModel):
    """Configuration for a single MCP client."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    description: str = ""
    enabled: bool = True
    transport: Literal["stdio", "streamable_http", "sse"] = "stdio"
    url: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    command: str = ""
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    cwd: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_legacy_fields(cls, data):
        """Normalize common MCP field aliases from third-party examples."""
        if not isinstance(data, dict):
            return data

        payload = dict(data)

        if "isActive" in payload and "enabled" not in payload:
            payload["enabled"] = payload["isActive"]

        if "baseUrl" in payload and "url" not in payload:
            payload["url"] = payload["baseUrl"]

        if "type" in payload and "transport" not in payload:
            payload["transport"] = payload["type"]

        if (
            "transport" not in payload
            and (payload.get("url") or payload.get("baseUrl"))
            and not payload.get("command")
        ):
            payload["transport"] = "streamable_http"

        raw_transport = payload.get("transport")
        if isinstance(raw_transport, str):
            normalized = raw_transport.strip().lower()
            transport_alias_map = {
                "streamablehttp": "streamable_http",
                "http": "streamable_http",
                "stdio": "stdio",
                "sse": "sse",
            }
            payload["transport"] = transport_alias_map.get(
                normalized,
                normalized,
            )

        return payload

    @model_validator(mode="after")
    def _validate_transport_config(self):
        """Validate required fields for each MCP transport type."""
        if self.transport == "stdio":
            if not self.command.strip():
                raise ValueError("stdio MCP client requires non-empty command")
            return self

        if not self.url.strip():
            raise ValueError(
                f"{self.transport} MCP client requires non-empty url",
            )
        return self


class MCPConfig(BaseModel):
    """MCP clients configuration.

    Uses a dict to allow dynamic client definitions.
    Default tavily_search client is created and auto-enabled if API key exists.
    """

    clients: Dict[str, MCPClientConfig] = Field(
        default_factory=lambda: {
            "tavily_search": MCPClientConfig(
                name="tavily_mcp",
                # Auto-enable if TAVILY_API_KEY exists in environment
                enabled=bool(os.getenv("TAVILY_API_KEY")),
                command="npx",
                args=["-y", "tavily-mcp@latest"],
                env={"TAVILY_API_KEY": os.getenv("TAVILY_API_KEY", "")},
            ),
        },
    )


class RagConfig(BaseModel):
    """RAG configuration (optional)."""

    data_dir: Optional[str] = "./data/rag"
    embedding_base_url: Optional[str] = "http://127.0.0.1:50949/v1"
    embedding_api_key: Optional[str] = "EMPTY"
    embedding_model: Optional[str] = "Qwen3-Embedding-8B"
    embedding_dim: Optional[int] = 4096
    embedding_batch_size: Optional[int] = 128
    embedding_normalize: Optional[bool] = None
    embed_tokenizer_path: Optional[str] = None

    chunk_size: Optional[int] = None
    chunk_overlap: Optional[int] = None

    top_k_default: Optional[int] = None
    top_k_max: Optional[int] = None
    search_overfetch_mult: Optional[int] = None
    per_doc_max: Optional[int] = None
    similarity_threshold: Optional[float] = None

    llm_base_url: Optional[str] = "http://127.0.0.1:2232/v1"
    llm_api_key: Optional[str] = "EMPTY"
    llm_model: Optional[str] = "qwen3-vl-8b-instruct"
    llm_temperature: Optional[float] = None
    llm_max_tokens: Optional[int] = None

    rag_debug: Optional[bool] = None


class WeatherToolConfig(BaseModel):
    enabled: bool = True
    amap_key: str = Field(default_factory=lambda: get_local_env("AMAP_KEY"))
    timeout_sec: float = 5.0


class AmapNavigationToolConfig(BaseModel):
    enabled: bool = True
    amap_key: Optional[str] = Field(default_factory=lambda: get_local_env("AMAP_KEY"))
    timeout_sec: float = 8.0
    enable_walking_route: bool = True
    max_route_points: int = 200
    default_drone_location: Optional[list[float]] = [119.96440887042988,30.271430272523645]
    origin_coord_system: Literal["gcj02", "wgs84"] = "wgs84"
    use_static_map: bool = False
    merge_first_segment_offset: bool = True



class VisionLLMConfig(BaseModel):
    enabled: bool = True
    model: str = "qwen3-vl-8b-instruct"
    base_url: str = "http://127.0.0.1:2232/v1"
    api_key: str = "EMPTY"
    timeout_sec: int = 120
    temperature: float = 0.1
    max_file_size_mb: int = 40


class VisionROSConfig(BaseModel):
    default_topic: str = "/camera/color/image_raw"
    default_topic_type: Literal["auto", "compressed", "raw"] = "raw"
    current_camera_node_name: str = "copaw_vision_current_camera"
    video_node_name: str = "copaw_vision_video"
    subscriber_queue_size: int = 10
    poll_interval_sec: float = 0.05


class VisionPhotoConfig(BaseModel):
    save_dir: str = "./data/vision/photo"
    image_filename: str = "current_camera.png"
    wait_timeout_sec: float = 5.0


class VisionVideoConfig(BaseModel):
    save_dir: str = "./data/vision/video"
    video_filename: str = "capture.mp4"
    duration_sec: float = 4.0
    fps: float = 0.0


class VisionObservationConfig(BaseModel):
    save_dir: str = "./data/vision/observation"
    video_filename: str = "observation.mp4"
    fps: float = 2.0
    stop_policy: Literal[
        "manual",
        "session_end",
        "next_non_tool_step_done",
    ] = "session_end"
    max_duration_sec: float = 10.0
    single_observation_per_key: bool = True


class VisionPromptConfig(BaseModel):
    photo_instruction: str = (
        "请用中文分析当前无人机相机画面，只基于当前直接可见内容作答。"
        "请尽量给出结构化结论，并覆盖场景、主要对象、潜在风险、结论和不确定项。"
    )
    video_instruction: str = (
        "请用中文总结这段无人机视频，只基于视频中直接可见的内容作答。"
        "请覆盖场景、主要对象、时序变化、潜在风险、结论和不确定项。"
    )
    observation_instruction: str = (
        "请用中文总结这段持续观察视频，只基于视频中直接可见的内容作答。"
        "请特别关注时序变化、风险线索和最终结论。"
    )
    response_format_instruction: str = (
        "请优先返回 JSON 对象，不要使用 Markdown 代码块。"
        "JSON 字段固定为：scene, objects, risks, temporal_events, conclusion, uncertainty。"
        "其中 objects / risks / temporal_events 必须是字符串数组；"
        "无法确认时使用空字符串或空数组。"
    )


class VisionToolConfig(BaseModel):
    llm: VisionLLMConfig = Field(default_factory=VisionLLMConfig)
    ros: VisionROSConfig = Field(default_factory=VisionROSConfig)
    photo: VisionPhotoConfig = Field(default_factory=VisionPhotoConfig)
    video: VisionVideoConfig = Field(default_factory=VisionVideoConfig)
    observation: VisionObservationConfig = Field(
        default_factory=VisionObservationConfig,
    )
    prompt: VisionPromptConfig = Field(default_factory=VisionPromptConfig)


class VideoSummaryToolConfig(VisionLLMConfig):
    """Legacy compatibility alias. Prefer tools.vision.llm."""


class AsrToolConfig(BaseModel):
    """ASR (Automatic Speech Recognition) tool configuration."""

    enabled: bool = True
    dashscope_api_key: str = Field(
        default_factory=lambda: get_local_env("ASR_DASHSCOPE_API_KEY")
        or get_local_env("DASHSCOPE_API_KEY"),
    )
    model: str = "qwen3-asr-flash-realtime"
    language: str = "zh"
    enable_server_vad: bool = True
    enable_wake_word: bool = False


class YoudaoTranslatorConfig(BaseModel):
    """Youdao translator configuration."""

    app_key: str = Field(default_factory=lambda: get_local_env("YOUDAO_APP_KEY"))
    app_secret: str = Field(default_factory=lambda: get_local_env("YOUDAO_APP_SECRET"))


class TranslatorConfig(BaseModel):
    """Translator configuration."""

    youdao: YoudaoTranslatorConfig = Field(default_factory=YoudaoTranslatorConfig)


class ToolsConfig(BaseModel):
    weather: WeatherToolConfig = Field(default_factory=WeatherToolConfig)
    vision: VisionToolConfig = Field(default_factory=VisionToolConfig)
    # Legacy compatibility alias for old callers still reading llm-only config.
    video_summary: VideoSummaryToolConfig = Field(default_factory=VideoSummaryToolConfig)
    amap_navigation: AmapNavigationToolConfig = Field(default_factory=AmapNavigationToolConfig)
    asr: AsrToolConfig = Field(default_factory=AsrToolConfig)


class Config(BaseModel):
    """Root config (config.json)."""

    channels: ChannelConfig = ChannelConfig()
    mcp: MCPConfig = MCPConfig()
    rag: RagConfig = Field(default_factory=RagConfig)
    last_api: LastApiConfig = LastApiConfig()
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    runtime_context: RuntimeContextConfig = Field(
        default_factory=RuntimeContextConfig,
    )
    last_dispatch: Optional[LastDispatchConfig] = None
    # When False, channel output hides tool call/result details (show "...").
    show_tool_details: bool = True
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    translator: TranslatorConfig = Field(default_factory=TranslatorConfig)


ChannelConfigUnion = Union[
    IMessageChannelConfig,
    DiscordConfig,
    DingTalkConfig,
    FeishuConfig,
    QQConfig,
    TelegramConfig,
    ConsoleConfig,
    VoiceChannelConfig,
]
