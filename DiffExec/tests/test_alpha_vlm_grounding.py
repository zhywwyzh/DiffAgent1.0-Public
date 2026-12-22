"""Check VlmClient's HTTP protocol and observation results without a model."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = Path(os.environ.get(
    "VLN_ALPHA_TEST_BIN_DIR", ROOT / "ros_ws/ros_utils/devel/lib/diff_exec",
))
GRAMMAR = """root ::= bbox
bbox ::= "false" | "[" coord sep coord sep coord sep coord "]"
coord ::= [0-9] | [1-9] [0-9] | [1-9] [0-9] [0-9] | "1000"
sep ::= "," " "?
"""
BOX = "[125, 125, 875, 625]"
HIT = '{"visible":true,"mark":"D7","waypoint":[1.2,0.0,0.0]}'
ABSENT = '{"visible":false,"waypoint":null}'


def choice(content, reason="stop"):
    return {"message": {"content": content}, "finish_reason": reason}


class CompletionHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send_json(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/v1/models":
            self.send_error(404)
            return
        self.send_json({"data": [{"id": "test-model"}]})

    def do_POST(self):
        # Only chat completions count as inference. Record even unexpected calls.
        index = len(self.server.posts)
        self.server.posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        if self.path != "/v1/chat/completions" or index >= len(self.server.responses):
            self.send_error(400, "unexpected inference")
            return
        response = self.server.responses[index]
        if response is None:
            self.send_error(500, "inference failed")
        elif isinstance(response, str):
            self.send_json({"choices": [choice(response)]})
        else:
            self.send_json(response)


class GroundingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), CompletionHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def invoke(self, *responses, mode="bbox_or_false", prefix=None, target="chair"):
        self.server.responses = responses
        self.server.posts = []
        env = os.environ.copy()
        env.pop("DIFF_EXEC_IMAGE_PREFIX", None)
        if prefix is not None:
            env["DIFF_EXEC_IMAGE_PREFIX"] = prefix
        url = f"http://127.0.0.1:{self.server.server_port}/v1"
        output = subprocess.check_output(
            [str(BIN_DIR / "test_alpha_vlm_grounding"), url, mode, target], env=env,
        )
        self.assertEqual(len(self.server.posts), len(responses))
        for request in self.server.posts:
            if mode in ("default", "bbox_or_false"):
                self.assertEqual(request["grammar"], GRAMMAR)
            elif mode == "indexed":
                self.assertEqual(request["grammar"],
                                 f"root ::= {json.dumps(HIT)} | {json.dumps(ABSENT)}\n")
            else:
                self.assertNotIn("grammar", request)
            self.assertIs(request["cache_prompt"], mode == "two_stage" and prefix == "1")
        return json.loads(output)

    def check_observation(self, result, ok, bbox=None):
        self.assertEqual(result["ok"], ok, result)
        self.assertEqual(result["visible"], bbox is not None, result)
        self.assertEqual(result["finish"], bbox is not None, result)
        self.assertEqual(result["bbox"], bbox, result)
        if not ok:
            self.assertTrue(result["raw"])

    def test_default_box_one_request(self):
        result = self.invoke(BOX, mode="default", target=" chair ")
        self.check_observation(result, True, [80, 80, 560, 400])
        request, = self.server.posts
        self.assertEqual(request["model"], "test-model")
        self.assertEqual(request["max_tokens"], 256)
        self.assertFalse(request["stream"])
        self.assertFalse(request["chat_template_kwargs"]["enable_thinking"])
        user, = request["messages"]
        self.assertEqual(user["role"], "user")
        image, prompt = user["content"]
        self.assertEqual(image["type"], "image_url")
        self.assertTrue(image["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(prompt, {"type": "text", "text": (
            "\nTarget: chair.\nIf the target is not visible, return false. Otherwise return "
            "its bounding box [x1,y1,x2,y2]. Output nothing else."
        )})

    def test_single_stage_clips_padding_and_ignores_image_prefix(self):
        result = self.invoke("[0,0,1000,1000]", prefix="1")
        self.check_observation(result, True, [0, 0, 640, 480])

    def test_false_is_successful_absence(self):
        self.check_observation(self.invoke("false"), True)

    def test_indexed_request_uses_candidate_grammar_and_marked_jpeg(self):
        for reply in (HIT, ABSENT):
            with self.subTest(reply=reply):
                result = self.invoke(reply, mode="indexed", prefix="1")
                self.assertEqual(result, {"ok": True, "visible": reply == HIT, "raw": reply})
                request, = self.server.posts
                self.assertEqual(request["max_tokens"], 196)
                self.assertFalse(request["stream"])
                image, prompt = request["messages"][0]["content"]
                self.assertTrue(image["image_url"]["url"].startswith("data:image/jpeg;base64,"))
                self.assertTrue(prompt["text"].startswith("首先判断「chair」"))
                self.assertIn("D7 (", prompt["text"])

    def test_indexed_rejects_incomplete_ambiguous_or_unlisted_choices(self):
        for reply in ({"choices": [choice(HIT, "length")]},
                      {"choices": [choice(HIT), choice(ABSENT)]}, HIT.replace("1.2", "1.3")):
            with self.subTest(reply=reply):
                result = self.invoke(reply, mode="indexed")
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"])

    def test_incomplete_or_invalid_response_fails_after_one_request(self):
        for response in (
            {"choices": [choice(BOX, "length")]},
            {"choices": [{"message": {"content": "false"}}]},
            {"choices": [choice(BOX), choice("false")]},
            "[1,2,", "false extra", BOX + " extra", "true", '"false"', "null",
            '{"bbox_2d":[1,2,3,4]}', "[1,2,3]", '[1,2,"3",4]', "[1.5,2,3,4]",
            "[1.0,2,3,4]", "[1e0,2,3,4]", "[true,2,3,4]", "[-1,2,3,4]", "[1,2,1001,4]",
            "[3,2,1,4]", "[1,2,3,2]", "[50,800,700,950]", None,
        ):
            with self.subTest(response=response):
                self.check_observation(self.invoke(response, prefix="1"), False)

    def test_invalid_input_sends_no_request(self):
        self.check_observation(self.invoke(mode="unknown"), False)
        self.check_observation(self.invoke(target="  "), False)

    def test_explicit_two_stage_only_caches_with_exact_opt_in(self):
        for prefix in (None, "true", "1"):
            with self.subTest(prefix=prefix):
                result = self.invoke("true", BOX, mode="two_stage", prefix=prefix)
                self.check_observation(result, True, [80, 80, 560, 400])
                first, second = (post["messages"][0]["content"] for post in self.server.posts)
                self.assertEqual(first[0], second[0])
                self.assertIn("true or false", first[1]["text"])
                self.assertIn("bounding box", second[1]["text"])
        self.check_observation(self.invoke("false", mode="two_stage", prefix="1"), True)

    def test_chat_does_not_use_grounding_grammar_or_cache(self):
        result = self.invoke("A chair.", mode="chat", prefix="1", target="What is here?")
        self.assertEqual(result, {"ok": True, "answer": "A chair."})


if __name__ == "__main__":
    unittest.main()
