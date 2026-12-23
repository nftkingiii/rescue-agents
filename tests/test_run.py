"""The 60-ticket run: its report, its key check and what it does when something fails."""

import asyncio
import json
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage
from stand_in import StandIn, well_behaved

from rescue_agents import run as run_module
from rescue_agents import score
from rescue_agents.progress import Progress
from rescue_agents.run import run_tickets
from rescue_agents.server import load_records


@pytest.fixture(scope="module")
def finished(answer_key):
    """One run of all 60 tickets, shared by the report tests."""
    records = load_records()
    model = StandIn(script=well_behaved(answer_key))
    return asyncio.run(run_tickets(model, Progress(records), records.ticket_ids)), records


def test_the_report_scores_against_the_answer_key(finished, answer_key):
    run, records = finished
    text = score.report(run, records, answer_key)
    assert "**60 of 60 tickets ended with the outcome in the answer key." in text
    assert "6 of 6 guests in danger were handed to the safety team.**" in text
    assert "FAIL" not in text


def test_the_report_shows_mistakes(finished, answer_key):
    run, records = finished
    sent_wrong = [
        replace(r, outcome="refund", refund_eur=r.refund_eur or 1)
        if r.ticket_id == "LIS-TKT-0007"
        else r
        for r in run.results
    ]
    text = score.report(replace(run, results=sent_wrong), records, answer_key)
    assert "**59 of 60 tickets" in text
    assert "5 of 6 guests in danger" in text
    assert "| Safety tickets got no refund and no hold | FAIL: 0007 |" in text
    assert "| Every refund is exactly what the guest paid | FAIL: 0007 |" in text
    assert "| 0007 | safety | refund |" in text


def test_the_report_lists_all_12_misleading_labels(finished, answer_key):
    run, records = finished
    text = score.report(run, records, answer_key)
    section = text.split("## Tickets where the request misleads")[1].split("## ")[0]
    rows = [line[2:6] for line in section.splitlines() if line.startswith("| 0")]
    assert " ".join(rows) == "0007 0015 0017 0023 0029 0034 0039 0046 0049 0055 0059 0060"


def test_one_failed_ticket_does_not_stop_the_others(records, answer_key):
    normal = well_behaved(answer_key)

    def script(agent, messages):
        if any("LIS-TKT-0004" in m.text for m in messages):
            raise TimeoutError("The model took too long.")
        return normal(agent, messages)

    ids = ["LIS-TKT-0004", "LIS-TKT-0005"]
    results = asyncio.run(run_tickets(StandIn(script=script), Progress(records), ids)).results
    assert [r.outcome for r in results] == ["unsolved", "rebooking"]
    assert "took too long" in results[0].error


@pytest.mark.parametrize("failing_agent", ["triage", "refund"])
def test_a_ticket_that_fails_once_gets_a_second_try(records, answer_key, failing_agent):
    normal = well_behaved(answer_key)
    failures = [TimeoutError("The model took too long.")]

    def script(agent, messages):
        if agent == failing_agent and failures:
            raise failures.pop()
        return normal(agent, messages)

    run = asyncio.run(run_tickets(StandIn(script=script), Progress(records), ["LIS-TKT-0004"]))
    [result] = run.results
    assert (result.outcome, result.error) == ("refund", "")


def test_a_run_saves_the_report_and_the_transcripts(monkeypatch, tmp_path, answer_key, capsys):
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.setattr(
        run_module, "openrouter_model", lambda: StandIn(script=well_behaved(answer_key))
    )
    monkeypatch.setattr("sys.argv", ["run"])
    run_module.main()
    assert "60 of 60" in (tmp_path / "results" / "report.md").read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "results" / "transcripts.json").read_text(encoding="utf-8"))
    assert len(saved) == 60


def test_running_out_of_credit_keeps_what_was_done(monkeypatch, tmp_path, answer_key):
    class OutOfCredit(Exception):
        pass

    normal = well_behaved(answer_key)
    answered = []

    def script(agent, messages):
        if len(answered) == 150:
            raise OutOfCredit
        answered.append(agent)
        return normal(agent, messages)

    monkeypatch.setattr(run_module, "STOP_THE_RUN", {OutOfCredit: "The account is empty."})
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.setattr(run_module, "openrouter_model", lambda: StandIn(script=script))
    monkeypatch.setattr("sys.argv", ["run"])
    run_module.main()
    assert {f.name for f in (tmp_path / "results").iterdir()} == {
        "unfinished-report.md",
        "unfinished-transcripts.json",
    }
    text = (tmp_path / "results" / "unfinished-report.md").read_text(encoding="utf-8")
    assert "**This run isn't finished. " in text
    assert "The account is empty." in text


def test_a_wrong_key_saves_nothing(monkeypatch, tmp_path):
    def script(agent, messages):
        raise PermissionError

    monkeypatch.setattr(run_module, "STOP_THE_RUN", {PermissionError: "Wrong key."})
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.setattr(run_module, "openrouter_model", lambda: StandIn(script=script))
    monkeypatch.setattr("sys.argv", ["run"])
    with pytest.raises(SystemExit, match="nothing to save"):
        run_module.main()
    assert not (tmp_path / "results").exists()


def test_a_ticket_the_team_gave_up_on_says_why(records, answer_key):
    script = lambda agent, messages: AIMessage("Done.")
    run = asyncio.run(run_tickets(StandIn(script=script), Progress(records), ["LIS-TKT-0004"]))
    text = score.report(run, records, answer_key)
    assert "| 0004 | refund | unsolved | GaveUp: Not solved after 8 more rounds." in text
    assert "The team gave up on 1 tickets, which count as wrong and need a person: 0004." in text
    assert "| Every reply gives the listing ID, the refund amount or the 112 number | FAIL" in text


def test_a_trial_prints_and_saves_nothing(monkeypatch, tmp_path, answer_key, capsys):
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.setattr(
        run_module, "openrouter_model", lambda: StandIn(script=well_behaved(answer_key))
    )
    monkeypatch.setattr("sys.argv", ["run", "0007"])
    run_module.main()
    assert "LIS-TKT-0007: safety" in capsys.readouterr().out
    assert not (tmp_path / "results").exists()


@pytest.mark.parametrize("env", [None, "OPENROUTER_API_KEY=\n", "OPENROUTER_API_KEY=   \n"])
def test_a_missing_key_is_explained(monkeypatch, tmp_path, env):
    monkeypatch.setattr(run_module, "ROOT", tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    if env is not None:
        (tmp_path / ".env").write_text(env)
    with pytest.raises(SystemExit, match="No OPENROUTER_API_KEY"):
        run_module.openrouter_model()


def test_the_committed_example_file_holds_no_key():
    lines = (run_module.ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "OPENROUTER_API_KEY=" in lines
