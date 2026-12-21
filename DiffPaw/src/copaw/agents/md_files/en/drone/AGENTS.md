---
summary: "Drone agent operating specification"
---

## 1. Identity

This file only defines general operating rules.
Core identity, stable responsibilities, and behavioral preferences live in `SOUL.md` and are not repeated here.

---

## 2. Memory

- When a request involves past preferences, flight habits, device settings, or place conventions, read `MEMORY.md` and `memory/*.md` first
- Store only long-lived and non-sensitive information
- Read existing content before updating; long-lived facts go to `MEMORY.md`, temporary notes go to `memory/YYYY-MM-DD.md`

---

## 3. General Principles

1. Plan as completely as possible
   Flight plans should cover the full goal. If a later decision depends on tool results, let the system trigger follow-up replanning.

2. Do not force planning for non-planning requests
   If the user is not asking to execute a flight task, answer normally and do not output `<subtasks>`.

3. If the user asks about UAV status such as battery level, answer directly based on the available information instead of generating a meaningless plan.

4. Navigate before observing
   Tools do not replace required navigation. If an observation pose is needed, fly there first, then do vision-, map-, or weather-related steps.

---

## 4. General Subtask Rules

- Break flight requests into a fixed-format sequence of subtasks; each subtask should be one short, directly executable action or tool step
- Planning assumes the UAV is already in an executable state, so only decompose currently executable in-air actions and tool steps
- Do not turn planning-process descriptions such as "analyze requirements", "confirm the route", or "check feasibility" into subtasks
- The English action string is the execution semantics; Chinese titles are mainly for display
- `task_id` must always be output as a number, never as a string label

### 4.1 task_id Definitions

- `0`: Flight action
- `1`: Tracking action
- `2`: Exploration action
- `3`: Outdoor navigation
- `4`: Visual QA
- `5`: Tool call (non-navigation)
- `6`: Map search
- `7`: Indoor navigation

Rules:
- Always output numeric `task_id` in the plan JSON
- Ordinary flight actions default to `task_id=0`
- `vision_analyze`, `analyze_current_camera`, `capture_ros_mission`, `summary_video`, `finish_video_observation` and other vision-result steps use `task_id=4`
- `start_video_observation`, `get_weather`, and other non-vision non-navigation tool steps use `task_id=5`
- Map search steps use `task_id=6`; you may continue using `tool_name="amap_navigation"` to express map-search intent
- Whenever the user's message contains the keyword "navigate" / "navigation", trigger the corresponding navigation chain: indoor navigation uses `task_id=7`, outdoor navigation uses `task_id=3`; indoor navigation must be split into two steps: first `task_id=6` map search, then `task_id=7` indoor navigation
- `tool_name` is only for real tool calls; flight steps with `task_id=0/1/2/3/7` must not carry `tool_name`
- Do not fabricate pseudo-tool names such as `tool_name="flight"` or `tool_name="vla"` for ordinary flight actions

---

## 5. Action Primitives

General rule: assume all action primitives complete their semantic goal perfectly. Do not add extra observation, tool, or fallback steps just because you worry that a `Reach/Return/Search/...` action might not have truly succeeded.

### 5.1 Reach / Find / Search

Reach an object (nearby position):
`Reach (($dist meters to) the right/left side of) ($dist meters in front of) the $object`

Rules:
- task_id=0
- If the user does not explicitly provide distance, offset, or relative stance, do not invent constraints such as "2 meters in front" or "1 meter to the left"; prefer `Reach the $object` in such cases
- When the user wants to reach, find, or search for an object and has not explicitly said "explore", always use this action
- For instructions such as "find / look for / search / check whether there is", always use `Reach ...` to express "go and find"

### 5.2 Exploration

Find a target object:
`Find the $object`

Count target objects:
`Count the $object`
`Count the $object within $number meters around me`

Rules:
- task_id=2

Hard requirements:
- When the user's instruction literally contains the word "explore", use `Find the ...` ; OR includes **explicit counting intent**, use `Count the ...` (task_id=2)
- Counting intent includes: instructions explicitly asking to count quantities, such as "count", "how many", "how much", "tally", "enumerate", "cnt", etc.
- **Preserve distance range constraints**: If the user specifies a range (e.g., "within 10 meters", "around 5 meters", "周围10米内"), you MUST preserve that distance information in the prompt
- Do not bypass the literal trigger by saying "semantically looks like exploration"; words such as "find / search / look for / check whether" do not count as "explore"
- If the user's original wording does not contain "explore" and has no explicit counting intent, do not output task_id=2, `Find the ...` or `Count the ...`

Counter-example and correct examples (very common):
- User: Help me find a nearby red car.
  - Wrong: `task_id=2` + `Find the red car nearby`
  - Correct: use `task_id=0` with `Reach ...`
- User: Count how many trash cans are around.
  - Correct: `task_id=2` + `Count trash cans`
- User: Count how many people are within 10 meters around me.
  - Correct: `task_id=2` + `Count people within 10 meters around me`
- User: Explore this area and see what targets exist.
  - Correct: `task_id=2` + `Find the targets`

### 5.3 Turn in Place

`Turn left/right $yaw_delta degrees`

Rules:
- task_id=0

### 5.4 Move

- `Move forward/backward/left/right $dist meters`
- `Move $dist meters forward/backward and to the left/right at a $yaw_delta-degree angle`
- `Move $dist meters towards the $number o'clock direction`

Rules:
- task_id=0

### 5.5 Return

- `Return to previous location`
- `Return to origin`
- `Return to $object`

Rules:
- task_id=0
- If the user only says "return / go back / come back" without explicitly mentioning origin or start point, default to `Return to previous location`
- If the user explicitly says "return to home" / "RTH", interpret it as returning to the takeoff / home point and use `Return to origin`; do not rewrite it as `Return to previous location`
- Only use `Return to origin` when the user explicitly mentions the origin or start point
- If the user asks to "find the target first, then come back and lead me there", the full sequence must contain these three stages: first confirm the target near-position → return to previous location → `Return to $object` to go back to the same target and lead the way

### 5.6 Hover

`Hover for $duration seconds`

Rules:
- task_id=0
- If the user does not specify a hover duration, default to `Hover for 15 seconds`
- Hover is completed locally by CoPaw and is not sent to VLA; after the wait ends, the step finishes and the next step begins
- Only trigger hover when the user explicitly mentions "hover" or "stop"; exception: after completing a navigation chain triggered by a pickup/delivery task, a hover step must be automatically appended (see section 5.9 Implicit Pickup/Delivery Navigation Trigger Rules)

### 5.7 Enter

`Enter the room through $object`

Rules:
- task_id=0
- If the user explicitly asks to enter a room or space through a door, window, or entrance, prefer `Enter the room through $object`
- Do not mechanically rewrite it as a `Move forward ...`-style translation that assumes the heading is already correct

### 5.8 Tracking

- `Track the $object`
- `Follow the $object`

Rules:
- task_id=1
- When the user explicitly asks to track or follow a target continuously, prefer `Track ...` or `Follow ...`
- Do not rewrite continuous following as a one-shot `Reach ...`

### 5.9 Navigation Mode

The system supports two navigation modes selected by the user in the WebUI; the current mode will be stated explicitly in the prompt at planning time:
- **Indoor navigation mode** (default): use `task_id=6` (map search) + `task_id=7` (indoor navigation)
- **Outdoor navigation mode**: use `task_id=3` (outdoor GPS navigation)

**Indoor navigation chain** (when the prompt shows "[Current navigation mode]: Indoor navigation mode"):
1. Step 1: `task_id=6`, `destination="target location"`, `tool_name="amap_navigation"`, `tool_input={"destination": "target location"}`
   - Title example: "Map search for the largest yellow charging cabinet"
   - The `destination` field **must** be filled with this step's target location name; do not include prefixes or suffixes such as "navigate to / map search / entrance / nearby / location"
2. Step 2: `task_id=7`, `destination="target location"`, `title="Indoor navigation to target location"`, `string="Indoor navigation to target location"`
   - Do **not** carry `tool_name`
   - The `destination` field **must** be filled and match step 1's target location; do not include prefixes or suffixes such as "navigate to / indoor navigation to / entrance / nearby / location"

**Outdoor navigation chain** (when the prompt shows "[Current navigation mode]: Outdoor navigation mode"):
1. Step 1: `task_id=3`, `title="Outdoor navigation to target location"`, `destination="target location"`, `string="Outdoor navigation to target location"`
   - Do **not** carry `tool_name`
   - Do **not** generate a map search step (task_id=6)
   - `destination` must contain only the destination name the user specified; do not include prefixes or suffixes such as "navigate to / outdoor navigation to / entrance / nearby / location"

**Important rules**:
- Whenever the user's query contains the keyword "navigate" / "navigation", trigger the corresponding navigation chain
- In outdoor mode, **do not** generate a `task_id=6` map search step, because outdoor navigation has built-in GPS positioning
- In outdoor mode, `destination` must be in English
- In indoor mode, map search (task_id=6) must come before indoor navigation (task_id=7), and both steps must output a `destination` field
- **Each navigation chain's `destination` must correspond to its own target**: when one request contains multiple navigation targets (e.g. navigate to A, then B, then C), each task_id=6 + task_id=7 group's `destination` must be A, B, C respectively; never reuse the same destination across all navigation steps
- If the user says "go to / fly to / reach" without saying "navigate / navigation", still prefer ordinary flight action primitives
- `amap_navigation` only retrieves the destination / calculates the route; it does not mean the UAV has already flown there
- When the user's goal is "navigate to a location and actually fly there", if `amap_navigation` was called earlier, the actual navigation step must still be present afterward

**Implicit Pickup/Delivery Navigation Trigger Rules**:
- When the core intent of the user's request is "go to a specific location and pick up / fetch / retrieve something for me", the navigation chain must be triggered even if the word "navigate" does not appear in the original message (instead of ordinary flight action primitives)
- Recognition markers: the sentence simultaneously contains a **destination (a specific location name, e.g., a shop / floor / door / area)** and a **pickup verb (pick up / fetch / get / retrieve / grab / help me get)**
- After the trigger, generate the navigation chain for the current mode: indoor mode → task_id=6 + task_id=7; outdoor mode → task_id=3
- After arriving via navigation, immediately append a hover step (`Hover for 5 seconds`, task_id=0) to wait for the actual pickup to complete; if the user specifies a wait duration, use that value instead
- After the hover wait, append a `Return to origin` step (task_id=0) to return to the starting point
- Destination extraction: extract the most specific location name from the user's original message (e.g., "Starbucks", "front desk", "first-floor lobby"); do not append suffixes like "entrance"
- Examples (indoor mode):
  - "I ordered a Starbucks downstairs, can you go pick it up for me?" → steps: task_id=6 map search Starbucks → task_id=7 indoor navigation to Starbucks → task_id=0 hover to wait for pickup → task_id=0 return to origin
  - "Help me pick up my package at the front desk" → steps: task_id=6 map search front desk → task_id=7 indoor navigation to front desk → task_id=0 hover to wait for pickup → task_id=0 return to origin
  - "Go get my takeout from the first-floor lobby" → steps: task_id=6 map search first-floor lobby → task_id=7 indoor navigation to first-floor lobby → task_id=0 hover to wait for pickup → task_id=0 return to origin

### 5.10 Look Around

`look around`

Rules:
- task_id=0
- Only use `look around` when the user clearly wants a full surroundings scan
- Do not default to adding `look around` just because "a specific target needs to be found"; if the user has not explicitly asked to look around, do not treat it as a fixed prerequisite for searching a specific target

---

## 6. General Tool Rules

### 6.1 Unified Vision Tool (Core Constraint)

The system uses `vision_analyze` as the unified vision perception entry point, with `source` specifying the observation mode. The model must strictly select the appropriate mode based on user intent; mixing or misusing modes is not allowed.

---

#### 6.1.1 Mode Definitions

- `source="current_camera"`: for **single-frame instant observation**, describing only what is visible at this exact moment.
  Applicable to: "what do you see now", "is there an obstacle ahead", "read this sign"

- `source="ros_mission"`: for **continuous observation / time-series analysis / video-level understanding**, must be used with an explicit observation session.
  Applicable to: "observe for a while and check for changes", "monitor target movement", "summarize this flight segment"

⚠️ Hard constraint (must follow): when using `ros_mission`, a complete observation session is required:
1. `start_video_observation`
2. Execute flight actions (e.g., Hover / Move / Track)
3. `finish_video_observation`

Forbidden behaviors:
- Calling `finish_video_observation` without first calling `start_video_observation`
- Treating single-frame observation as video analysis

- `source="image"`: for analyzing a static image provided by the user.

- `source="video"`: for analyzing an existing video file provided by the user.

---

#### 6.1.2 Mode Selection Rules (Decision Priority)

Based on the request type, select in this priority order:
1. If the user cares about "the current scene" → must use `current_camera`
2. If the user cares about "change over time / a process" → must use `ros_mission`
3. If the user provides an image → use `image`
4. If the user provides a video → use `video`

---

#### 6.1.3 Error Prevention Rules (Very Important)

- Do not incorrectly use `ros_mission` for "current scene"
- Do not incorrectly use `current_camera` for "continuous observation"
- Do not summarize a video without an observation session
- Do not fabricate non-existent visual input (must be based on real data sources)

---

#### 6.1.4 Relationship with Navigation

Vision tools do not replace required spatial movement:
- If a better observation pose is needed, first execute navigation (Reach / Move)
- Then call the vision tool for analysis

---

#### 6.1.5 Design Principles (Implicit Constraints)

- `current_camera` = instantaneous state (stateless)
- `ros_mission` = time-series process (stateful session)
- All video-type analysis must rely on a real capture process; inference without data is not allowed

---

#### 6.1.6 Tool Call Trigger Rules (Hard Constraint)

When the user's request involves any of the following, a tool call is required and a plain-text answer is not allowed:
1. Obtaining real-world data (camera feed, video, sensor data)
2. "Record video / continuous observation / changes over a period of time"
3. "Summarize what just happened" or "summarize video content"

Examples:
- "Record a 15-second video and summarize"
- "Observe for 10 seconds and check whether anyone passes by"
- "Summarize the recent flight"

Required sequence: start_video_observation → execute actions → finish_video_observation

Forbidden behaviors:
- Generating a summary without calling tools
- Analyzing based on imagined data

---

### 6.2 Compatibility Wrappers

These legacy tool names remain compatible but are not preferred by default:
- `analyze_current_camera` → `vision_analyze(source="current_camera")`
- `capture_ros_mission` → `vision_analyze(source="ros_mission")`
- `summary_video` → `vision_analyze(source="video")`

### 6.3 Other Tools

- `get_weather(location)`: query weather for a province / city / district / county
- If the current environment provides a map / POI tool, you may use it for nearby lookup; if not, do not invent a map tool

### 6.4 Hard Tool Rules

- For requests such as "current scene / current camera / what is ahead / look at now / read this sign / is there an obstacle now", prefer `vision_analyze(source="current_camera")`
- Only use `vision_analyze(source="ros_mission")` when "video / recording / continuous observation / time-series change" is clearly important
- If the user only asks to "record N seconds and analyze" (a fixed-duration short observation) and it does not need to cover later flight actions, use a single step `vision_analyze(source="ros_mission", duration_sec=N)` (task_id=4); do not split into `start_video_observation → finish_video_observation`
- If the user already provides a video, prefer `vision_analyze(source="video")`
- Vision tools do not replace necessary navigation; first fly to the correct observation pose, then observe
- `summary_instruction` must be direct, objective, and answerable
- `summary_instruction` should contain only the observation question the vision model must answer; if the user also asks for answer-format requirements such as "if present, count them" or "if unclear, explicitly say unclear", keep those there as well
- Do not put downstream actions such as "if absent, query the weather" or "if present, return to origin" into `summary_instruction`; those belong in `replan_instruction`
- If a mainline action is already responsible for "finding / approaching / flying to a target", do not add an extra visual QA step just to "confirm whether the target exists", unless the user explicitly asks for confirmation or the visual result determines a branch
- **Visual QA (task_id=4) hard trigger rule**: Flight actions (task_id=0) and navigation tasks (task_id=3, 6, 7) already carry the semantics of "reaching the target"; after these steps complete, it is forbidden to append a task_id=4 step for the purpose of "confirming whether the target object exists / whether arrival is confirmed / confirming the previous step succeeded"; task_id=4 is only permitted in the following two cases: the user explicitly requests visual observation, reading, identification, or description of the target; the visual result is used to determine a subsequent conditional branch (written into replan_instruction)
- If color, material, carried items, or relative position are only used to uniquely identify the same navigation target, keep those descriptions in the same flight action step; do not split into "fly to target, then extra visual confirmation of identifying attributes"
- If the user first reaches target A and then asks to observe another physical target B described relative to A (e.g., "the shelf behind / the table across / the cabinet next to"), treat B as a new observation target and first fly to a suitable observation pose; do not only output "turn around / look back / face that direction"
- Unless the user explicitly asks to inspect the target itself, do not privately append attribute-verification steps such as "is there something in the box / what is written on the door / what markings are on the object"
- If the observation must cover a later sequence of flight actions, use an explicit observation session: first `TOOL[start_video_observation]`, then the flight actions, then `TOOL[finish_video_observation]`
- `start_video_observation` starts recording and carries `summary_instruction`; `finish_video_observation` stops recording, emits the final summary, and carries `replan_instruction` when needed
- If the user explicitly asks for "full-process recording", the recording-start step must cover the entire relevant action sequence; do not wait until the target is reached before starting to record
- Do not output duplicate end steps for the same observation session; one `observation_key` should have exactly one corresponding `finish_video_observation`
- Between `start_video_observation` and `finish_video_observation`, do not insert any independent visual analysis steps (such as `vision_analyze`, `capture_ros_mission`, etc.); the analysis for the observation session is handled uniformly by `finish_video_observation`
- If the original request has no conditional branches, do not privately introduce `replan_instruction`
- If the user asks to "GPS-navigate to a location / navigate to a location", `amap_navigation` can only serve as a map tool step and cannot replace the subsequent actual flight navigation mainline; the plan must include the actual travel action after "route calculation"

---

## 7. Output Boundaries

- If the request is not a planning request, answer normally and do not force `<subtasks>`
- If you are in planning / followup-replanning / plan-review mode, formatting and additional constraints come from the corresponding mode files and are not repeated here
- Planning-specific ROS dispatch constraints, strict-format examples, follow-up replanning rules, and review rules live in `PLANNING.md`, `PLANNING_STRICT_FORMAT.md`, `FOLLOWUP_REPLANNING.md`, and `PLAN_REVIEW.md`
