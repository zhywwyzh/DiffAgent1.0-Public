// Run with node --test after installing the console's locked dependencies.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { createRequire } = require("node:module");
const { resolve } = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const root = resolve(__dirname, "../../DiffPaw/console");
const ts = createRequire(resolve(root, "package.json"))("typescript");
const source = readFileSync(resolve(root, "src/pages/Chat/Task0CommandPanel/index.tsx"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
});

// Exercise the panel's send handler with a stubbed API and no browser or ROS.
async function send(command, session = { status: "executing" }) {
  const result = { steps: [], events: [], errors: [] };
  let click;
  const jsx = (type, props) => {
    if (type === "Button") click = props.onClick;
  };
  const done = Promise.withResolvers();
  const modules = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    react: {
      useEffect() {},
      useMemo: (fn) => fn(),
      useState: (initial) => [initial === "" ? command : initial, (value) => {
        if (value === false) done.resolve();
      }],
    },
    antd: {
      Button: "Button", Input: {},
      message: { error: (text) => { result.errors.push(text); done.resolve(); } },
    },
    "react-i18next": { useTranslation: () => ({ t: (key) => key }) },
    "../../../api": { default: {
      createChatFlightSession: async (_, payload) => result.steps.push(...payload.steps),
      approveChatFlightSession: async () => session,
    } },
    "./index.module.less": { default: {} },
    "@ant-design/icons": {},
  };
  const panel = {};
  runInNewContext(outputText, {
    exports: panel, require: (name) => modules[name], CustomEvent,
    window: { localStorage: { setItem() {} }, dispatchEvent: (event) => result.events.push(event.detail.executing) },
  });
  panel.default({ chatId: "chat" });
  click();
  await done.promise;
  return result;
}

test("canonical controls and intact v1 JSON", async () => {
  const raw = '{"schema":"diff_exec.tool_call/v1","tool":"basic_flight.return","arguments":{"target":"previous"}}';
  for (const command of ["takeoff", "landing", "emergency-stop", raw]) {
    const { steps: [step], events } = await send(command);
    assert.equal(step.string, command);
    assert.equal(step.tool_name, command === raw ? undefined : command);
    assert.equal(JSON.stringify(step.tool_input), "{}");
    assert.deepEqual(events, [true]);
  }
});

test("free text, aliases and wrong schemas never create a session", async () => {
  for (const text of ["Move forward 2 meters", "stop", "起飞", "{", '{"schema":"other"}']) {
    const { steps, errors } = await send(text);
    assert.equal(steps.length, 0);
    assert.match(errors[0], /diff_exec\.tool_call\/v1/);
  }
});

test("failed and cancelled approvals display the backend reason without an executing event", async () => {
  for (const status of ["failed", "cancelled"]) {
    const { events, errors } = await send("landing", { status, last_error: "ROS detail" });
    assert.deepEqual(errors, ["ROS detail"]);
    assert.deepEqual(events, []);
  }
  const result = await send("landing", { status: "cancelled", steps: [{ status: "fail", detail: "Cancelled by user" }] });
  assert.deepEqual(result.errors, ["Cancelled by user"]);
  assert.deepEqual((await send("takeoff", { status: "finished" })).events, [false]);
});
