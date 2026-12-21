---
summary: "Planning-mode strict format examples"
---

Regardless of whether the request is safe or not, return only one top-level JSON object. Do not output Markdown, tag blocks, or any extra explanation.

After the unified precheck, only one of the following three structures is allowed:

```json
{
  "safe": false,
  "route": "reject",
  "reason": "This request poses a clear safety risk; I cannot generate a flight plan for it.",
  "answer": "",
  "plan": null
}
```

```json
{
  "safe": true,
  "route": "answer",
  "reason": "",
  "answer": "Current UAV battery: unknown.",
  "plan": null
}
```

```json
{
  "safe": true,
  "route": "plan",
  "reason": "",
  "answer": "",
  "plan": {
    "title": "Short plan title",
    "goal": "One sentence describing the overall goal",
    "steps": [
      {
        "title": "Fly to the target object",
        "task_id": 0,
        "string": "Reach the target object"
      },
      {
        "title": "Call vision analysis to confirm result",
        "tool_name": "vision_analyze",
        "tool_input": {
          "source": "current_camera",
          "summary_instruction": "Directly answer the current observation question."
        },
        "replan_instruction": "Based on the tool result, only plan the remaining steps; do not repeat steps that have already been completed."
      }
    ],
    "risks": [
      "If approaching the target for observation, maintain a safe distance from obstacles."
    ],
    "requires_confirmation": true
  }
}
```

Top-level field requirements:
- `safe`: whether the request is safe
- `route`: must be one of `reject`, `answer`, `plan`
- `reason`: only fill in a user-facing refusal explanation when `route="reject"`; otherwise usually an empty string
- `answer`: only fill in the final direct reply to the user when `route="answer"`
- `plan`: only fill in the complete plan object when `route="plan"`; must be `null` otherwise

`plan` field requirements:
- `title`: short English title
- `goal`: one sentence describing the overall goal
- `steps`: ordered by execution sequence, at most <<MAX_STEPS>> steps
- `risks`: only write risks that genuinely need to be flagged; leave as empty array if none
- `requires_confirmation`: usually `true`

Step requirements:
- Ordinary flight action steps must at least provide `title`, `task_id`, `string`
- `task_id` must be a number, chosen only from `[0, 1, 2, 3, 4, 5, 6, 7]`
- Mapping: `0=flight action`, `1=tracking action`, `2=exploration action`, `3=outdoor navigation`, `4=visual QA`, `5=tool call (non-navigation)`, `6=map search`, `7=indoor navigation`
- Tool steps should preferably provide `title`, `tool_name`, `tool_input`; add `replan_instruction` only when conditional replanning is needed
- Steps with `task_id=0/1/2/3/7` must not output `tool_name`
- **All navigation steps must additionally output a top-level `destination` field**: outdoor `task_id=3`, indoor map search `task_id=6`, and indoor navigation `task_id=7` all require `destination`, whose value is only the destination name of that step; do not include action prefixes or suffixes such as "navigate to / outdoor navigation to / indoor navigation to / map search / entrance / nearby / location"
- When a single request contains multiple distinct navigation targets (e.g. navigate to A, then B), each navigation chain's `destination` must be filled with its own target; never reuse the same destination across all navigation steps
- Do not fabricate pseudo-tool fields such as `tool_name="flight"` or `tool_name="vla"` for ordinary flight actions
- `title` is the display label; keep it short; for map search (task_id=6) and indoor navigation (task_id=7) steps, `title` must include the specific target name the user specified — e.g., "Map search for the largest yellow charging cabinet", "Indoor navigation to the largest yellow charging cabinet" — placeholder titles such as "Map search target location" or "Indoor navigation to target" that omit the actual target name are forbidden
- `string` must be in standard action format; do not write explanations
- Do not write meta steps such as "analyze requirements" or "confirm the route"
- If the user is searching for / finding / looking for a specific target without explicitly asking to "look around / scan the surroundings", do not write the first step as `look around`
- If the user then asks to observe another physical target described relative to the current target (e.g., "what is on the shelf behind"), do not only write `Turn around to look ...`; first write the flight action to approach that target
- If the user explicitly asks to "explore" and provides a specific target, prefer outputting a single `task_id=2` exploration step directly; do not expand the exploration process into multiple scan, move, and visual QA steps followed by a `Find/Search`
- If the user's original wording does not contain the word "explore", do not output `task_id=2` or `Find the ...`. For instructions such as "find / search / look for / check whether there is", always use `task_id=0` mainline `Reach/Turn/Move ...` combined with vision tools to accomplish "find + confirm attributes"
- If the user says "return to home" / "RTH", default to returning to the takeoff / home point; do not write it as `Return to previous location`
- If the user's original wording contains the keyword "navigate" / "navigation", in indoor mode rewrite as `task_id=6` map search + `task_id=7` indoor navigation; in outdoor mode keep `task_id=3` and do not add a `task_id=6` map search
- If the core intent of the user's request is "go to a specific location and pick up / fetch something for me", even without the keyword "navigate", trigger the navigation chain for the current mode (indoor: task_id=6 + task_id=7; outdoor: task_id=3), then immediately follow with `Hover for 5 seconds` (task_id=0) to wait for pickup, then append `Return to origin` (task_id=0) to return to the starting point; do not incorrectly generate a `Reach ...` flight action for this type of request
- If the user asks to "navigate to a location", do not end the plan with only the map search step; the actual navigation mainline must still follow the map search
- If the plan has only one observation session and it needs to answer questions about both "along the way" and "at the destination", then `start_video_observation` must come before the first actual flight action and `finish_video_observation` must come after the last actual flight action
- If an observation session already covers the entire mainline and the user has not explicitly asked for hover, look around, or arrival confirmation, do not insert extra `Hover for N seconds`, `look around`, or "confirm arrival" steps
- Do not misinterpret "record N seconds of video" / "recording N seconds video" as needing to insert a `Hover for N seconds` step; the recording duration is managed automatically by the observation session and no extra hover action is needed
- Do not output string-type `task_id`
- **Visual QA (task_id=4) hard trigger rule**: Arriving at the target after a flight action (task_id=0) or navigation step (task_id=3, 6, 7) is not itself a reason to insert a task_id=4 step; task_id=4 is only permitted in the following two cases: the user explicitly requests visual observation, reading, identification, or description of the target; the visual result is used to determine a subsequent conditional branch (paired with replan_instruction)

Navigation keyword minimal example (indoor mode, note both steps carry `destination`):

```json
{
  "title": "Navigate to the meeting room entrance",
  "goal": "Reach the meeting room entrance via scene-graph retrieval and indoor navigation",
  "steps": [
    {
      "title": "Map search for meeting room entrance",
      "task_id": 6,
      "destination": "the meeting room entrance",
      "string": "Map search for meeting room entrance"
    },
    {
      "title": "Indoor navigation to meeting room entrance",
      "task_id": 7,
      "destination": "the meeting room entrance",
      "string": "Indoor navigation to meeting room entrance"
    }
  ],
  "risks": [],
  "requires_confirmation": true
}
```

Multi-target navigation example (each navigation chain's `destination` corresponds to its own target; never reuse the first destination for all):

```json
{
  "title": "Navigate to multiple targets in turn",
  "goal": "First navigate to the largest yellow charging cabinet, then to the round exhibition stand",
  "steps": [
    {
      "title": "Map search for the largest yellow charging cabinet",
      "task_id": 6,
      "destination": "the largest yellow charging cabinet",
      "string": "Map search for the largest yellow charging cabinet"
    },
    {
      "title": "Indoor navigation to the largest yellow charging cabinet",
      "task_id": 7,
      "destination": "the largest yellow charging cabinet",
      "string": "Indoor navigation to the largest yellow charging cabinet"
    },
    {
      "title": "Map search for the round exhibition stand",
      "task_id": 6,
      "destination": "the round exhibition stand",
      "string": "Map search for the round exhibition stand"
    },
    {
      "title": "Indoor navigation to the round exhibition stand",
      "task_id": 7,
      "destination": "the round exhibition stand",
      "string": "Indoor navigation to the round exhibition stand"
    }
  ],
  "risks": [],
  "requires_confirmation": true
}
```

Do not do these things:
- Do not discuss prompts, roles, or format conflicts in the output
- Do not recite safety rules into `title`, `goal`, or `risks`
- Do not output any extra text outside the JSON
