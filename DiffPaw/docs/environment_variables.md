# CoPaw 环境变量总览

本文根据当前仓库代码扫描整理，目标是汇总“代码里确实会读取、并且会影响运行行为”的重要环境变量。

说明：

- 本文只写环境变量，不写 `config.json` 字段
- 标准操作系统变量如 `ProgramFiles`、`XDG_DATA_HOME` 不在本文范围内
- 某些变量是内部运行标记，也会单独标注出来
- `runtime context` 相关变量另有专项文档：[`runtime_context_env.md`](./runtime_context_env.md)

## 核心路径与基础运行

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `COPAW_WORKING_DIR` | `~/.copaw` | CoPaw 工作目录 | `config.json`、`jobs.json`、`chats.json`、memory、skills 等都基于它 |
| `COPAW_SECRET_DIR` | `${COPAW_WORKING_DIR}.secret` | 敏感文件目录 | 用于 secret/env store |
| `COPAW_JOBS_FILE` | `jobs.json` | 定时任务文件名 | 实际路径为 `WORKING_DIR/JOBS_FILE` |
| `COPAW_CHATS_FILE` | `chats.json` | 聊天状态文件名 | 实际路径为 `WORKING_DIR/CHATS_FILE` |
| `COPAW_CONFIG_FILE` | `config.json` | 配置文件名常量 | 当前 `get_config_path()` 仍固定返回 `WORKING_DIR/config.json`，所以这个变量现在不会改变配置文件路径 |
| `COPAW_HEARTBEAT_FILE` | `HEARTBEAT.md` | heartbeat 查询文件名 | 实际路径在工作目录下 |
| `COPAW_LOG_LEVEL` | `info` | 应用日志级别 | CLI 和应用启动都会读取 |
| `COPAW_RUNNING_IN_CONTAINER` | `false` | 标记当前是否在容器里运行 | 影响 Chromium 检测、浏览器行为等 |
| `COPAW_MODEL_PROVIDER_CHECK_TIMEOUT` | `5.0` | Provider 可达性检查超时秒数 | 解析失败时回退到 `5.0` |
| `COPAW_OPENAPI_DOCS` | `false` | 是否开放 `/docs`、`/redoc`、`/openapi.json` | 建议仅开发环境使用 |
| `COPAW_CORS_ORIGINS` | 空 | 逗号分隔的 CORS 白名单 | 为空时不启用 CORS 中间件 |
| `COPAW_ENABLED_CHANNELS` | 空 | 限制本次进程启用的 channel 列表 | 为空表示不做过滤，加载所有可用 channel |

## 启动、自举与前端静态资源

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `COPAW_DISABLE_AUTO_ENV_SETUP` | 未设置 | 禁用 `copaw app` 自动 `source setup.bash` | 设为 `1` 后不再自动注入 ROS/PYTHONPATH 环境 |
| `COPAW_SOURCE_SETUP_SCRIPTS` | 自动探测 | 显式指定启动前要 `source` 的脚本列表 | 使用系统路径分隔符拼接多个脚本 |
| `COPAW_CONSOLE_STATIC_DIR` | 自动探测 | 指定 console 前端静态资源目录 | 不设时按 `console/dist` 等路径自动寻找 |
| `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` | 自动探测 | 显式指定 Playwright 要使用的 Chromium 可执行文件 | 常用于 Docker 或手工指定浏览器 |
| `COPAW_BROWSER_USE_DEFAULT` | `1` | 非容器环境下优先使用系统默认浏览器/已安装浏览器 | 主要影响 `browser_control` |
| `ENABLE_MEDIA_PANEL` | `false` | 是否启用右下角GPS/视频媒体面板 | 设为 `true`、`1` 或 `yes` 启用；通过 `/api/console/runtime-context` 返回给前端 |
| `COPAW_PLAN_APPROVAL_DEMO_MODE` | `false` | 计划演示模式：隐藏聊天页“人工干预”卡片，并允许待确认计划被新指令覆盖 | 设为 `true`、`1`、`yes`、`y` 或 `on` 启用；前端通过 `/api/console/runtime-context` 获取，后端收到新指令时会将旧的待确认计划标记为已跳过 |
| `MEDIA_PANEL_HISTORY_MODE` | `live_only` | 控制媒体面板首次打开时是否渲染既有 GPS 历史 | `full` 为返回并渲染当前进程内全部历史；`live_only` 为首次打开当前聊天页时丢弃旧历史，只渲染之后轮询到的新点；不清空后端 RTK 缓存，仅影响前端展示 |

内部运行标记：

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `COPAW_APP_ENV_BOOTSTRAPPED` | 未设置 | 标记启动环境是否已经自动注入过 |
| `COPAW_APP_SETUP_SCRIPTS` | 未设置 | 记录本次实际使用过的 setup 脚本列表 |
| `COPAW_RELOAD_MODE` | 未设置 | `uvicorn --reload` 时置为 `1`，主要影响 Windows 下 Playwright 模式选择 |

## Runtime Context

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `COPAW_RUNTIME_CONTEXT_BATTERY_TOPIC` | `/mavros/battery` | 指定 runtime context 读取电量的 ROS topic |
| `COPAW_RUNTIME_CONTEXT_BATTERY_TIMEOUT_SEC` | `5` | 读取一条 ROS 电量消息的等待超时 |
| `COPAW_RUNTIME_CONTEXT_ROS_NODE_NAME` | `copaw_runtime_context` | runtime context 用的 ROS 节点名 |
| `DRONE_BATTERY_VOLTAGE` | 无 | runtime context 电量回退值；ROS 不可用时使用 |

补充说明：

- 详见 [`runtime_context_env.md`](./runtime_context_env.md)
- 当前实现是“按请求读取”，不是固定频率订阅

## 飞行任务与 ROS Bridge

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `COPAW_FLIGHT_TASK_TOPIC` | `agent_prompt` | 飞行任务下发 ROS topic | `FlightRosBridge` 发布任务时使用 |
| `COPAW_FLIGHT_AGENT_LOG_TOPIC` | `/agent_run/log` | 飞行状态日志 topic | 订阅 agent 侧日志 |
| `COPAW_FLIGHT_ROS_NODE_NAME` | `copaw_flight_bridge` | 飞行桥接 ROS 节点名 | |
| `COPAW_FLIGHT_LOG_ENABLED` | `true` | 是否启用 ROS topic 日志采集 | |
| `COPAW_FLIGHT_LOG_TOPICS` | 内置默认列表 | 覆盖默认 topic 日志采集列表 | 逗号分隔；为空时使用代码内默认列表 |
| `COPAW_FLIGHT_LOG_DIR` | `./data/flight_logs` | 飞行 topic 日志目录 | |
| `COPAW_FLIGHT_LOG_FILE` | `flight_topics.txt` | 飞行 topic 日志文件名 | |
| `COPAW_FLIGHT_LOG_MAX_DEPTH` | `6` | ROS 消息序列化最大递归深度 | 用于日志裁剪 |
| `COPAW_FLIGHT_LOG_MAX_LIST_ITEMS` | `50` | ROS 数组/列表序列化最大元素数 | 用于日志裁剪 |
| `COPAW_FLIGHT_LOG_MAX_STRING_LENGTH` | `4000` | ROS 字符串序列化最大长度 | 用于日志裁剪 |

与 ROS 网络联通强相关、但不是 CoPaw 自定义的标准变量：

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `ROS_MASTER_URI` | ROS 默认 | 影响 vision/ROS 订阅与连接 |
| `ROS_IP` | ROS 默认 | 影响跨主机 ROS 通信 |
| `ROS_HOSTNAME` | ROS 默认 | 影响跨主机 ROS 通信 |

## RTK 与无人机位置

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `RTK_ENABLED` | `true` | 是否启用 RTK 模式 | 显式设为假会直接禁用 RTK 初始化 |
| `COPAW_RTK_TOPIC` | `/rtk/gps_position` | RTK ROS topic | |
| `COPAW_RTK_MESSAGE_PACKAGE` | `rtk_publisher` | RTK ROS 消息包名 | 默认会从 `<package>.msg` 里找 `GPSPosition` |
| `COPAW_RTK_MAX_AGE_SECONDS` | `10.0` | RTK 位置新鲜度窗口 | 超过该时长则回退到 fallback 位置 |
| `/home/hj/hj/CoPaw/docs/environment_variables.md` | `default_location` | 统一控制导航起点来源 | `pre_navigation`：读取 `data/rtk/pre_navigate.json` 预设路线；`default_location`：使用默认起始点；`rtk`：严格读取 `/rtk/gps_position` 的实时 RTK 坐标作为起点 |
| `DRONE_DEFAULT_LOCATION` | 119.961104,30.273141 | 默认无人机位置 | 格式为 `经度,纬度`；主要在 `NAVIGATE_MODE=default_location` 时作为算路起点，且也会作为 RTK fallback 位置 |
| `USE_AMAP_STATIC_MAP` | `false` | 是否启用高德静态地图 | 设为 `true`、`1` 或 `yes` 启用；启用后 WebUI 悬浮面板将使用高德静态地图作为底图，历史轨迹和规划路径通过 SVG 叠加层绘制；静态地图仅在初始化时生成一次，后续不再更新；需要配置 `AMAP_KEY` 才能正常使用 |


## Agent、Memory 与自动 RAG

### Agent / Memory

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `ENABLE_MEMORY_MANAGER` | 未设置 | 设为 `false` 时禁用 memory manager |
| `COPAW_REGISTER_LEGACY_MEMORY_SEARCH` | `false` | 重新注册旧版 `memory_search` 工具别名 |
| `ENABLE_TRUNCATE_TOOL_RESULT_TEXTS` | `false` | 在未触发完整 memory compact 时，允许截断 tool result 文本 |
| `COPAW_MEMORY_COMPACT_KEEP_RECENT` | `3` | memory compact 时保留最近消息数 |
| `COPAW_MEMORY_COMPACT_RATIO` | `0.7` | compact 阈值占上下文窗口的比例 |

### Auto-RAG

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `COPAW_AUTO_RAG` | `true` | 是否启用自动 RAG 上下文注入 |
| `COPAW_AUTO_RAG_MAX_RESULTS` | `5` | 自动 RAG 最多取多少条结果 |
| `COPAW_AUTO_RAG_MIN_SCORE` | `0.1` | 自动 RAG 最低分数阈值 |
| `COPAW_AUTO_RAG_MAX_CHARS` | `4000` | 自动注入的 RAG 文本最大字符数 |

## RAG 环境变量

### 自动预热 / 自动导入

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `RAG_AUTO_INGEST` | 未设置 | 启动时自动执行 RAG ingest | 设为 `1` 启用 |
| `RAG_AUTO_INSERT` | 未设置 | `RAG_AUTO_INGEST` 的旧名字 | 已废弃，但仍兼容 |
| `RAG_AUTO_INGEST_PATHS` | 空 | 指定自动 ingest 的文件或目录列表 | 逗号分隔；为空时默认 ingest `settings.docs_dir` |

### 检索与索引基础参数

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `RAG_DATA_DIR` | `./data/rag` | RAG 数据根目录 |
| `RAG_CHUNK_SIZE` | `500` | 文档切块大小 |
| `RAG_CHUNK_OVERLAP` | `100` | 文档切块重叠大小 |
| `RAG_TOP_K_DEFAULT` | `8` | 默认检索返回数 |
| `RAG_TOP_K_MAX` | `20` | 检索返回上限 |
| `RAG_SEARCH_OVERFETCH_MULT` | `5` | 检索过采样倍数 |
| `RAG_PER_DOC_MAX` | `3` | 单文档最多保留多少条候选 |
| `RAG_SIMILARITY_THRESHOLD` | `0.35` | 相似度阈值 |
| `RAG_DEBUG` | `false` | 是否启用 RAG debug |
| `RAG_INGEST_MAX_WORKERS` | `max(4, min(8, cpu_count))` | ingest 并发 worker 数 |
| `RAG_INGEST_COMMIT_CHUNK_BATCH` | `256` | ingest 批量提交大小 |
| `RAG_SKIP_UNCHANGED` | `true` | ingest 时跳过未变化文件 |

### Embedding 参数

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `RAG_EMBEDDING_BASE_URL` | `http://127.0.0.1:50949/v1` | embedding 服务地址 |
| `RAG_EMBEDDING_API_KEY` | `EMPTY` | embedding 服务 API key |
| `RAG_EMBEDDING_MODEL` | `Qwen3-Embedding-8B` | embedding 模型名 |
| `RAG_EMBEDDING_DIM` | `4096` | embedding 维度 |
| `RAG_EMBEDDING_BATCH_SIZE` | `128` | embedding 批大小 |
| `RAG_EMBEDDING_NORMALIZE` | `true` | 是否做向量归一化 |
| `RAG_EMBED_TOKENIZER_PATH` | 无 | tokenizer 路径 | 对 E5/Qwen embedding 的长度处理有影响 |
| `RAG_E5_TOKENIZER_PATH` | 无 | E5 tokenizer 兼容别名 | 仅在 E5 路径下使用 |
| `RAG_EMBED_QWEN_INSTRUCT` | 内置默认指令 | Qwen embedding query instruct 文本 | 仅 Qwen embedding 相关 |

### RAG LLM 参数

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `RAG_LLM_BASE_URL` | `http://127.0.0.1:2232/v1` | RAG 生成模型服务地址 |
| `RAG_LLM_API_KEY` | `EMPTY` | RAG 生成模型 API key |
| `RAG_LLM_MODEL` | `qwen3-vl-8b-instruct` | RAG 生成模型名 |
| `RAG_LLM_TEMPERATURE` | `0.2` | RAG 生成温度 |
| `RAG_LLM_MAX_TOKENS` | `512` | RAG 生成最大 token 数 |

## 模型 Provider 与外部服务

| 变量名 | 默认值 | 作用 | 备注 |
| --- | --- | --- | --- |
| `DASHSCOPE_API_KEY` | 无 | 当未配置 active LLM 时，作为模型工厂回退 API key | |
| `DASHSCOPE_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | DashScope 兼容接口地址 | 常量模块会读取 |
| `OLLAMA_HOST` | `http://localhost:11434` 系列默认 | Ollama provider 默认地址来源 | 代码会补齐协议与 `/v1` |
| `OPENAI_API_KEY` | 无 | vision LLM 配置缺省时的回退 key | 不是全局 LLM 首选来源 |
| `TAVILY_API_KEY` | 无 | 自动启用默认 `tavily_search` MCP client | 在 `config.json` 默认 MCP 配置中读取 |
| `AMAP_KEY` | 无 | 高德天气与导航工具的 API key | 若未设置，会再回退到 `config.json` 的 `tools.weather` / `tools.amap_navigation` |
| `GITHUB_TOKEN` | 无 | Skills Hub / GitHub 拉取 skill 时提升 rate limit | |
| `GH_TOKEN` | 无 | `GITHUB_TOKEN` 的兼容别名 | |

## Skills Hub

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `COPAW_SKILLS_HUB_HTTP_TIMEOUT` | `15` | Skills Hub 请求超时秒数 |
| `COPAW_SKILLS_HUB_HTTP_RETRIES` | `3` | Skills Hub 请求重试次数 |
| `COPAW_SKILLS_HUB_HTTP_BACKOFF_BASE` | `0.8` | Skills Hub 重试退避基数 |
| `COPAW_SKILLS_HUB_HTTP_BACKOFF_CAP` | `6` | Skills Hub 最大退避秒数 |
| `COPAW_SKILLS_HUB_BASE_URL` | `https://clawhub.ai` | Skills Hub 根地址 |
| `COPAW_SKILLS_HUB_SEARCH_PATH` | `/api/v1/search` | Skills Hub 搜索接口路径 |
| `COPAW_SKILLS_HUB_VERSION_PATH` | `/api/v1/skills/{slug}/versions/{version}` | Skills Hub 版本详情路径 |
| `COPAW_SKILLS_HUB_DETAIL_PATH` | `/api/v1/skills/{slug}` | Skills Hub 技能详情路径 |
| `COPAW_SKILLS_HUB_FILE_PATH` | `/api/v1/skills/{slug}/file` | Skills Hub 文件拉取路径 |

## 各消息 Channel

### Console

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `CONSOLE_CHANNEL_ENABLED` | `1` | 是否启用 console channel |
| `CONSOLE_BOT_PREFIX` | `[BOT] ` | console 回复前缀 |

### iMessage

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `IMESSAGE_CHANNEL_ENABLED` | `1` | 是否启用 iMessage channel |
| `IMESSAGE_DB_PATH` | `~/Library/Messages/chat.db` | iMessage 数据库路径 |
| `IMESSAGE_POLL_SEC` | `1.0` | 轮询间隔秒数 |
| `IMESSAGE_BOT_PREFIX` | `[BOT] ` | 回复前缀 |
| `IMESSAGE_MEDIA_DIR` | `~/.copaw/media` | 媒体文件缓存目录 |
| `IMESSAGE_MAX_DECODED_SIZE` | `10485760` | Base64 媒体最大解码字节数 |

### Discord

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `DISCORD_CHANNEL_ENABLED` | `1` | 是否启用 Discord channel |
| `DISCORD_BOT_TOKEN` | 空 | Discord bot token |
| `DISCORD_HTTP_PROXY` | 空 | Discord HTTP 代理 |
| `DISCORD_HTTP_PROXY_AUTH` | 空 | Discord 代理认证，格式通常为 `user:pass` |
| `DISCORD_BOT_PREFIX` | `[BOT] ` | 回复前缀 |

### DingTalk

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `DINGTALK_CHANNEL_ENABLED` | `1` | 是否启用 DingTalk channel |
| `DINGTALK_CLIENT_ID` | 空 | DingTalk app key/client id |
| `DINGTALK_CLIENT_SECRET` | 空 | DingTalk secret |
| `DINGTALK_BOT_PREFIX` | `[BOT] ` | 回复前缀 |
| `DINGTALK_MEDIA_DIR` | `~/.copaw/media` | 媒体缓存目录 |
| `DINGTALK_DM_POLICY` | `open` | 私聊接入策略 |
| `DINGTALK_GROUP_POLICY` | `open` | 群聊接入策略 |
| `DINGTALK_ALLOW_FROM` | 空 | 白名单发送者列表，逗号分隔 |

### Feishu

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `FEISHU_CHANNEL_ENABLED` | `0` | 是否启用 Feishu channel |
| `FEISHU_APP_ID` | 空 | Feishu app id |
| `FEISHU_APP_SECRET` | 空 | Feishu app secret |
| `FEISHU_BOT_PREFIX` | `[BOT] ` | 回复前缀 |
| `FEISHU_ENCRYPT_KEY` | 空 | 事件解密 key |
| `FEISHU_VERIFICATION_TOKEN` | 空 | 事件校验 token |
| `FEISHU_MEDIA_DIR` | `~/.copaw/media` | 媒体缓存目录 |

### QQ

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `QQ_API_BASE` | `https://api.sgroup.qq.com` | QQ Bot API 根地址 |
| `QQ_CHANNEL_ENABLED` | `1` | 是否启用 QQ channel |
| `QQ_APP_ID` | 空 | QQ bot app id |
| `QQ_CLIENT_SECRET` | 空 | QQ bot secret |
| `QQ_BOT_PREFIX` | 空 | 回复前缀 |
| `QQ_MARKDOWN_ENABLED` | `1` | 是否优先按 markdown 消息发送 |

### Telegram

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `TELEGRAM_CHANNEL_ENABLED` | `0` | 是否启用 Telegram channel |
| `TELEGRAM_BOT_TOKEN` | 空 | Telegram bot token |
| `TELEGRAM_HTTP_PROXY` | 空 | Telegram HTTP 代理 |
| `TELEGRAM_HTTP_PROXY_AUTH` | 空 | Telegram 代理认证 |
| `TELEGRAM_BOT_PREFIX` | 空 | 回复前缀 |
| `TELEGRAM_SHOW_TYPING` | `1` | 回复前是否发送 typing 状态 |

## 调试变量

| 变量名 | 默认值 | 作用 |
| --- | --- | --- |
| `COPAW_PLANNING_DEBUG_DUMP_ENABLED` | `0` | 是否写出 planning debug dump |
| `COPAW_PLANNING_DEBUG_DUMP_FILE` | `WORKING_DIR/debug/planning_context.jsonl` | planning debug dump 输出路径 |

## 备注

- 本文没有收录 `config.json` 里的字段。很多功能优先读配置文件，再用环境变量作为覆盖或回退。
- 当前 `config.json` 实际路径由 `COPAW_WORKING_DIR` 决定，默认是 `~/.copaw/config.json`。
- `COPAW_CONFIG_FILE` 虽然在常量里定义了，但当前代码中的 `get_config_path()` 没有使用它；如果你设置了这个变量，也不会改变 `config.json` 的实际读取路径。
