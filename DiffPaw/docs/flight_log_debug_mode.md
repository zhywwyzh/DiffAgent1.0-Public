# CoPaw Flight Log Debug Mode

这份文档说明 CoPaw Web UI 中“步骤返回日志”的 debug 开关。

当前执行计划卡片里的 step log 默认不显示。
只有显式打开 debug 模式时，前端才会渲染每个 step 的 `detail` 字段。

相关前端代码在：

- `console/src/pages/Chat/ExecutionPlanCard/index.tsx`

## 开关名称

统一使用下面这个 key：

```text
copaw_debug_flight_logs
```

## 默认行为

- 默认关闭
- 关闭时，执行计划卡片不显示无人机返回的 step log
- 打开时，执行计划卡片会显示 `liveSteps[index].detail`

## 打开方式

支持两种方式。

### 1. URL 参数

在页面 URL 后面追加：

```text
?copaw_debug_flight_logs=1
```

例如：

```text
http://<host>/chat?copaw_debug_flight_logs=1
```

只要参数值是下面之一，就会被认为是开启：

- `1`
- `true`
- `on`
- `yes`

### 2. localStorage

在浏览器控制台执行：

```js
localStorage.setItem("copaw_debug_flight_logs", "1");
```

然后刷新页面。

同样支持这些真值：

- `1`
- `true`
- `on`
- `yes`

## 关闭方式

### URL 参数关闭

可以去掉 URL 参数，或者显式设置为假值：

```text
?copaw_debug_flight_logs=0
```

### localStorage 关闭

浏览器控制台执行任意一种：

```js
localStorage.removeItem("copaw_debug_flight_logs");
```

```js
localStorage.setItem("copaw_debug_flight_logs", "0");
```

然后刷新页面。

## 优先级

优先级如下：

1. URL 参数
2. `localStorage`
3. 默认关闭

也就是说：

- 如果 URL 里带了 `copaw_debug_flight_logs`，前端优先使用 URL 参数
- 只有 URL 里没有这个参数时，才会读取 `localStorage`

## 当前显示内容

打开 debug 模式后，执行计划卡片会显示每个 step 的：

- `liveSteps[index].detail`

在当前 CoPaw 实现里，这通常是无人机侧 `/agent_run/log` 中原始 `record` 部分的 JSON 文本。

## 使用建议

- 日常演示或普通用户场景保持关闭
- 联调 CoPaw 与 VLA_Diff 的动作回传时打开
- 排查 action 与 agent log 的匹配问题时打开

