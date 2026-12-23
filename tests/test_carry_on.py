"""Stopping at a limit and carrying on, with the real OpenRouter client and a pretend OpenRouter.

The pretend one runs on this computer. The stand-in model writes its answers.
"""

import asyncio
import json
import re
from collections import Counter
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openrouter import ChatOpenRouter
from stand_in import StandIn, well_behaved

from rescue_agents import run as run_module
from rescue_agents.progress import Progress

FREE = "maker/model:free"
A_FULL_RUN = 34 * 4 + 20 * 3 + 6 * 3  # rebooking, refund and safety tickets


class PretendOpenRouter:
    """Answers `left` requests and then says 429, like a free account at its daily limit."""

    def __init__(self, script):
        self.script = script
        self.left = 10**6
        self.answered = 0
        self.refused = 0
        self.problems = []  # (status, headers) for the next requests, before anything else
        self.refuses = None  # a text that makes every request with it fail
        self.lock = Lock()

    def chat(self, body):
        with self.lock:
            if self.refuses and self.refuses in json.dumps(body):
                return 400, {}, {"error": {"code": 400, "message": "No."}}
            if self.problems:
                status, headers = self.problems.pop(0)
                return status, headers, {"error": {"code": status, "message": "No."}}
            if not self.left:
                self.refused += 1
                error = {"code": 429, "message": "Rate limit exceeded"}
                return 429, {}, {"error": error}
            self.left -= 1
            self.answered += 1
        names = frozenset(t["function"]["name"] for t in body["tools"])
        agent = StandIn(script=self.script, tool_names=names).agent
        answer = self.script(agent, _read(body["messages"]))
        message = {
            "role": "assistant",
            "content": answer.text or None,
            "tool_calls": [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": json.dumps(c["args"])},
                }
                for c in answer.tool_calls
            ],
        }
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0}
        reply = {"id": "g", "object": "chat.completion", "created": 1, "model": body["model"]}
        return 200, {}, {**reply, "system_fingerprint": None, "choices": [choice], "usage": usage}

    def key(self):
        requests = {"used": self.answered, "limit": 50, "remaining": self.left}
        return {"data": {"label": "test", "free_model_daily_requests": requests}}


def _read(messages):
    """The conversation as the stand-in expects it."""
    names, read = {}, []
    for message in messages:
        text = message.get("content") or ""
        if message["role"] == "tool":
            call_id = message["tool_call_id"]
            read.append(ToolMessage(text, tool_call_id=call_id, name=names[call_id]))
        elif message["role"] == "assistant":
            calls = [
                {"id": c["id"], "name": c["function"]["name"], "args": c["function"]["arguments"]}
                for c in message.get("tool_calls") or []
            ]
            names.update({c["id"]: c["name"] for c in calls})
            calls = [{**c, "args": json.loads(c["args"])} for c in calls]
            read.append(AIMessage(text, tool_calls=calls))
        else:
            read.append((HumanMessage if message["role"] == "user" else SystemMessage)(text))
    return read


@pytest.fixture
def openrouter(monkeypatch, tmp_path, answer_key):
    pretend = PretendOpenRouter(well_behaved(answer_key))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.send(*pretend.chat(body))

        def do_GET(self):
            self.send(200, {}, pretend.key())

        def send(self, status, headers, answer):
            text = json.dumps(answer).encode()
            self.send_response(status)
            for name, value in {**headers, "content-type": "application/json"}.items():
                self.send_header(name, value)
            self.send_header("content-length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENROUTER_API_BASE", f"http://127.0.0.1:{server.server_port}/api/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    monkeypatch.setenv("OPENROUTER_MODEL", FREE)
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.setattr(run_module, "FREE_PER_MINUTE", 60_000)
    monkeypatch.setattr(run_module, "MINUTE", 0.01)
    yield pretend
    server.shutdown()


@pytest.fixture
def command(monkeypatch, capsys):
    """Runs the command as someone would, and returns what it printed."""

    def run(*arguments):
        monkeypatch.setattr("sys.argv", ["run", *arguments])
        run_module.main()
        return capsys.readouterr().out

    return run


def read(tmp_path, name):
    return (tmp_path / "results" / name).read_text(encoding="utf-8")


# The daily limit


def test_a_run_over_several_days_repeats_nothing(openrouter, command, tmp_path):
    days = 0
    while not (tmp_path / "results" / "report.md").exists():
        openrouter.left = 50
        said = command()
        days += 1
        if days == 1:
            text = read(tmp_path, "unfinished-report.md")
            assert "Today's free requests are used up." in said
            assert said.endswith(f"To carry on, run this:\n{run_module.COMMAND}\n")
            [finished] = re.findall(r"(\d+) of 60 tickets are finished and \d+ are sorted", said)
            assert f"**This run isn't finished. {finished} of 60 tickets are done" in text
            assert f"**{finished} of {finished} tickets ended with the outcome" in text
    assert days == 5
    assert openrouter.answered == A_FULL_RUN == 214

    assert "**60 of 60 tickets ended with the outcome in the answer key." in read(
        tmp_path, "report.md"
    )
    assert "FAIL" not in read(tmp_path, "report.md")
    assert "| Model calls | 214 answered, " in read(tmp_path, "report.md")
    assert {f.name for f in (tmp_path / "results").iterdir()} == {"report.md", "transcripts.json"}
    saved = json.loads(read(tmp_path, "transcripts.json"))
    homes = Counter(r["listing_id"] for r in saved if r["listing_id"])
    assert len(homes) == 34
    assert set(homes.values()) == {1}


def test_the_report_names_each_day(openrouter, command, tmp_path, monkeypatch):
    class Clock(datetime):
        day = 23

        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, cls.day, 12, tzinfo=UTC)

    monkeypatch.setattr("rescue_agents.progress.datetime", Clock)
    openrouter.left = 150
    command()
    Clock.day = 24
    openrouter.left = 150
    command()
    days = "| Days it ran (UTC) | 23 December 2026 (150 calls), 24 December 2026 (64 calls) |"
    assert days in read(tmp_path, "report.md")
    assert f"| Model | {FREE}, through OpenRouter |" in read(tmp_path, "report.md")


def test_the_daily_limit_wastes_few_requests(openrouter, command):
    openrouter.left = 10
    command()
    assert openrouter.refused <= run_module.AT_ONCE


# Other limits and errors


def test_the_limit_per_minute_only_makes_it_wait(openrouter, command, tmp_path, monkeypatch):
    monkeypatch.setattr(run_module, "MINUTE", 0.2)
    openrouter.problems = [(429, {"retry-after": "1"}), (429, {})]
    said = command()
    assert "waits 1 seconds" in said
    assert "60 of 60 tickets ended" in read(tmp_path, "report.md")
    assert openrouter.answered == A_FULL_RUN


def test_a_limit_that_never_ends_stops_the_run(openrouter, command):
    openrouter.problems = [(429, {})] * 10**4
    with pytest.raises(SystemExit, match="Try again in an hour"):
        command()
    refused = 10**4 - len(openrouter.problems)
    assert refused <= run_module.AT_ONCE * run_module.TRIES


def test_the_client_never_repeats_a_failed_request_by_itself(openrouter, command, tmp_path):
    """Failed requests count towards the daily limit, so the report has to know about them."""
    openrouter.problems = [(502, {})] * 3
    command()
    assert f"| Model calls | {A_FULL_RUN} answered, 3 failed |" in read(tmp_path, "report.md")


def test_a_model_that_is_down_does_not_use_up_the_day(openrouter, command, tmp_path):
    openrouter.left = 20
    command()
    openrouter.left = 50
    openrouter.problems = [(502, {})] * 10**4
    assert "The model failed 5 times in a row." in command()
    assert 10**4 - len(openrouter.problems) < run_module.FAILURES + run_module.AT_ONCE
    assert not (tmp_path / "results" / "report.md").exists()


def test_the_error_text_alone_can_show_the_daily_limit():
    class Refusal(Exception):
        pass

    model = ChatOpenRouter(model=FREE, api_key="placeholder", base_url="http://127.0.0.1:9")
    daily = Refusal("Rate limit exceeded: free-models-per-day")
    assert asyncio.run(run_module.used_up_today(model, daily))
    # Neither the text nor OpenRouter can tell, so the run waits.
    assert not asyncio.run(run_module.used_up_today(model, Refusal("Rate limit exceeded")))


def test_the_reason_from_openrouter_is_shown(openrouter, command):
    openrouter.problems = [(404, {})] * 4
    with pytest.raises(SystemExit, match="can't offer the model named in .env. It said: No."):
        command()


def test_a_paid_model_is_not_slowed_down(openrouter, monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "anthropic/claude-haiku-5.5")
    paid = run_module.openrouter_model()
    assert paid.rate_limiter is None
    assert paid.max_retries == 2


def test_a_free_model_stays_under_20_requests_a_minute(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    monkeypatch.setenv("OPENROUTER_MODEL", FREE)
    limiter = run_module.openrouter_model().rate_limiter
    assert limiter.requests_per_second * 60 == 18
    assert limiter.max_bucket_size == 1  # so there is no burst at the start


# The saved progress


def test_a_finished_run_is_not_run_again_unless_asked(openrouter, command, tmp_path):
    command()
    first = read(tmp_path, "report.md")
    assert "already finished" in command()
    assert read(tmp_path, "report.md") == first
    assert openrouter.answered == A_FULL_RUN
    command("--start-over")
    assert openrouter.answered == 2 * A_FULL_RUN


def test_ctrl_c_in_the_middle_of_the_work_loses_nothing(openrouter, command, tmp_path, monkeypatch):
    normal, saves = Progress.save, []

    def save(progress, path):
        saves.append(path)
        if len(saves) == 75:  # the refunds and holds have begun, and other tickets are half done
            raise KeyboardInterrupt
        normal(progress, path)

    monkeypatch.setattr(Progress, "save", save)
    with pytest.raises(SystemExit, match="To carry on from here"):
        command()
    command()
    text = read(tmp_path, "report.md")
    assert "**60 of 60 tickets ended with the outcome in the answer key." in text
    assert "FAIL" not in text


def test_the_key_is_never_written_or_printed(openrouter, command, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "a-secret-key")
    openrouter.left = 30
    openrouter.problems = [(502, {})]
    assert "a-secret-key" not in command()
    written = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(written) == 3
    assert not [f for f in written if b"a-secret-key" in f.read_bytes()]


def test_one_run_cannot_mix_two_models(openrouter, command, monkeypatch):
    openrouter.left = 10
    command()
    monkeypatch.setenv("OPENROUTER_MODEL", "other/model:free")
    with pytest.raises(SystemExit, match=f"started with {FREE}, and .env now says other/model"):
        command()


def test_damaged_progress_is_explained(openrouter, command, tmp_path):
    (tmp_path / "progress").mkdir()
    (tmp_path / "progress" / "run.pickle").write_bytes(b"not a pickle")
    with pytest.raises(SystemExit, match="can't be read .* --start-over"):
        command()


def test_a_ticket_with_an_error_is_retried_by_the_next_run(openrouter, command, tmp_path):
    openrouter.refuses = "Ticket LIS-TKT-0004"
    assert "An error stopped these tickets: 0004. To retry only those, run this:" in command()
    assert not (tmp_path / "results" / "report.md").exists()
    unfinished = read(tmp_path, "unfinished-report.md")
    assert "59 of 60 tickets are done" in unfinished
    assert "Errors: 0004 (BadRequest" in unfinished
    assert "**59 of 59 tickets ended with" in unfinished
    openrouter.refuses = None
    before = openrouter.answered
    command()
    assert openrouter.answered - before <= 4
    assert "60 of 60 tickets ended" in read(tmp_path, "report.md")


def test_a_trial_keeps_away_from_the_saved_progress(openrouter, command, tmp_path):
    openrouter.left = 10
    command()
    before = (tmp_path / "progress" / "run.pickle").read_bytes()
    openrouter.left = 50
    assert "LIS-TKT-0007: safety" in command("0007")
    assert (tmp_path / "progress" / "run.pickle").read_bytes() == before


def test_progress_survives_the_file(openrouter, command, tmp_path):
    openrouter.left = 40
    command()
    saved = Progress.load(tmp_path / "progress" / "run.pickle")
    assert saved.usage.calls == 40
    assert saved.model == FREE


def test_git_ignores_the_saved_progress():
    ignored = (run_module.DATA.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "progress/" in ignored
