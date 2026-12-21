# ASR (语音识别) 模块开发说明文档

本手册记录了FlyAgent项目中 ASR 模块的方案迭代过程、核心技术实现方案以及使用指南，旨在为后续维护及功能扩展提供参考。

---

## 一、 方案迭代记录

项目采取循序渐进的开发策略，共经历了 4 个主要迭代阶段：

*   **迭代 1：核心服务构建**
    创建 ASR 后端服务模块，打通 WebSocket 连接与实时音频流处理逻辑。
*   **迭代 2：接口标准化**
    基于 FastAPI 创建路由，提供标准的 HTTP 接口供前端调用。
*   **迭代 3：前端功能实现**
    开发 `VoiceInput` 基础组件，实现浏览器端麦克风录音、音频解码、采样率转换及编码。
*   **迭代 4：系统集成**
    创建 `VoiceInputWrapper` 包装组件，将语音功能无缝集成至 AgentScope 聊天输入框。

---

## 二、 技术细节记录

### 1. 后端实现 (Python / FastAPI)

#### **核心服务层 (`src/copaw/asr/service.py`)**
*   **配置管理：** 使用 `AsrConfig` 数据类统一管理 API Key、模型 ID、采样率等参数。
*   **连接控制：** `AsrService` 类封装了与云端 ASR 服务（如 DashScope）的 WebSocket 通信：
    *   `_on_open`/`_on_message`: 处理会话建立、会话配置发送及转录结果提取。
    *   `send_audio_chunk`: 将音频数据切分为固定大小（3200 字节，约 0.1s PCM16 音频）分次发送。
*   **模式支持：** 实现 `_build_session_update_event()` 方法，灵活切换 **VAD (静音检测)** 模式。

#### **路由接口层 (`src/copaw/app/routers/asr.py`)**
*   **HTTP 接口：**
    *   `POST /asr/transcript`: 接收 Base64 编码的音频数据。
    *   `POST /asr/transcript-file`: 接收 Multipart 格式的音频文件。
*   **异步处理：** 利用后台线程运行 WebSocket 客户端，并设置 **10 秒超时** 保护，防止连接僵死。

### 2. 前端实现 (React / TypeScript)

#### **API 层与类型定义**
*   **类型声明 (`console/src/api/types/asr.ts`)**: 定义 `AsrTranscriptRequest` 与 `AsrTranscriptResponse` 接口。
*   **模块封装 (`console/src/api/modules/asr.ts`)**: 导出 `transcriptAudio` 和 `transcriptAudioFile` 方法。

#### **核心组件设计**
*   **`VoiceInput` 组件**:
    *   **录音控制**: 调用浏览器 `MediaRecorder` API 获取 WebM 格式音频流。
    *   **音频预处理**: 利用 `AudioContext` 将音频解码为原始 PCM，转换为 `Int16Array` (PCM16 格式) 并编码为 Base64。
    *   **状态反馈**: 录音时按钮显示为红色，识别过程中展示 Loading 图标。
*   **`VoiceInputWrapper` 组件**:
    *   **DOM 集成**: 自动查找 AgentScope 产生的 `textarea` 元素。
    *   **文本注入**: 将识别到的文本追加至输入框末尾，并手动触发 `input` 事件以确保 React 状态同步。
    *   **自动聚焦**: 识别完成后自动将光标重定位到输入框。

#### **样式与集成**
*   使用 **Ant Design** 按钮组件，并配合 `index.module.less` 实现 hover 与 active 的动画交互。
*   在 `defaultConfig.ts` 中通过 `morePrefixActions` 配置项将语音按钮挂载到聊天界面。

---

## 三、 音频处理全流程

1.  **采集**: 前端使用 `MediaRecorder` 录制音频（通常为 WebM/Opus 格式）。
2.  **转码**: 前端 `AudioContext` 解码后，提取 `Float32Array` 并转换为后端所需的 **PCM16 (16kHz)**。
3.  **传输**: 将数据转换为 **Base64** 字符串通过 HTTP POST 发送到后端。
4.  **分流**: 后端将 Base64 解码为二进制，按每块 **3200 字节** 循环推送到云端 WebSocket。
5.  **反馈**: 接收云端返回的 JSON 结果，解析最终 `transcript` 文本并回传前端。

---

## 四、 环境要求与依赖

### 1. 配置要求
*   **API Key**: 需设置环境变量 `DASHSCOPE_API_KEY` 或修改 `~/.copaw/config.json`。
*   **权限**: 浏览器必须获得 **麦克风访问权限**（通常要求页面运行在 HTTPS 或 localhost 下）。

### 2. 核心依赖
*   **后端**: `websocket-client`, `fastapi`, `uvicorn`
*   **前端**: `antd` (Icons/Buttons), `react`, `typescript`

---

## 五、 使用说明

1.  **启动录音**: 点击聊天输入框左侧的 **麦克风按钮**。
2.  **录音指示**: 按钮变红并提示“正在录音...”，此时可进行说话。
3.  **停止识别**: 再次点击按钮，系统将停止采集并显示加载图标，进入识别阶段。
4.  **文本填入**: 识别成功后，文字将自动填入输入框，您可以继续编辑或直接发送。
5.  **错误提示**: 若发生网络异常或 API 调用失败，界面将通过全局 Message 弹出错误详情。