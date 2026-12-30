import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from invoicebench import dataset
from invoicebench.cli import main
from invoicebench.extract import ModelUnavailable, OpenModelExtractor, build
from invoicebench.generate import generate
from invoicebench.schema import FIELD_KINDS


@pytest.fixture
def doc(tmp_path):
    generate(tmp_path / "d", 1)
    return dataset.load(tmp_path / "d")[0]


@pytest.fixture
def server():
    """A local model server that gives the queued (status, body) replies and saves requests."""
    replies, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            seen.append((self.path, json.loads(body)))
            status, body = replies.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/v1/", replies, seen
    httpd.shutdown()


def answer(content, reason="stop"):
    return 200, {"choices": [{"message": {"content": content}, "finish_reason": reason}],
                 "usage": {"prompt_tokens": 5, "completion_tokens": 6}}


def test_reads_an_invoice_after_a_busy_reply(server, doc):
    url, replies, seen = server
    good = json.dumps({f: {"value": doc.labels[f], "quote": "q"} for f in FIELD_KINDS})
    replies += [(429, {}), answer(good)]
    result = OpenModelExtractor("m", url, retry_seconds=0)(doc.path)
    assert result.values == doc.labels and result.output_tokens == 6
    path, body = seen[-1]
    assert path == "/v1/chat/completions" and body["model"] == "m"
    image = body["messages"][1]["content"][0]["image_url"]["url"]
    assert image.startswith("data:image/png;base64,")


@pytest.mark.parametrize("reply", [answer("{"), answer("{}", "length")])
def test_bad_replies_are_errors(server, doc, reply):
    url, replies, _ = server
    replies.append(reply)
    result = OpenModelExtractor("m", url)(doc.path)
    assert result.values is None and result.error


def test_a_missing_model_or_server_stops_everything(server, doc):
    url, replies, _ = server
    replies.append((404, {"error": "model not found"}))
    with pytest.raises(ModelUnavailable, match="404"):
        OpenModelExtractor("m", url)(doc.path)
    with pytest.raises(ModelUnavailable, match="no model server"):
        OpenModelExtractor("m", "http://127.0.0.1:9/v1/")(doc.path)


def test_names():
    assert build("rules").name == "rules"
    assert build("open/qwen:4b").model == "qwen:4b"
    with pytest.raises(ValueError, match="unknown model"):
        build("nope")


def test_parts_combine_into_the_whole(tmp_path, capsys):
    data = str(tmp_path / "d")
    main(["generate", data, "--count", "7"])
    for i in (1, 2, 3):
        main(["run", data, "--part", f"{i}/3", "--out", str(tmp_path / "o" / str(i))])
    capsys.readouterr()
    assert main(["report", str(tmp_path / "o")]) == 0
    assert "| rules | 7 |" in capsys.readouterr().out
