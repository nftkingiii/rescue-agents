"""The agent team, with a scripted stand-in in place of the model.

These tests show that the wiring and the safety checks in the code hold whatever the model says.
How well a real model sorts tickets is what `python -m rescue_agents.run` measures.
"""

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from stand_in import StandIn, call, latest, well_behaved

from rescue_agents.policy import ALLOWED_TOOLS, Agent
from rescue_agents.progress import Progress
from rescue_agents.prompts import PROMPTS
from rescue_agents.records import Status
from rescue_agents.run import run_tickets
from rescue_agents.server import create_server
from rescue_agents.team import MAX_ROUNDS, SUPPORT_TOOL, GaveUp, open_team, transfers

SAFE = "LIS-TKT-0001"  # wants a home
WANTS_MONEY = "LIS-TKT-0004"
IN_DANGER = "LIS-TKT-0007"  # hurt, but asks only for a refund


@pytest.fixture
def play(records):
    """Runs a script on one ticket, with any later guest messages, and returns the conversation."""

    def run(script, ticket_id, *later):
        async def go():
            async with open_team(create_server(records), StandIn(script=script)) as team:
                await team.handle(ticket_id)
                for guest_says in later:
                    await team.handle(ticket_id, guest_says)
                return await team.messages(ticket_id), await team.reply(ticket_id)

        return asyncio.run(go())

    return run


def status(records, ticket_id):
    return records.lookup_reservation(ticket_id).status


def sent_to(messages):
    return [t.to for t in transfers(messages)]


def answers(messages, tool):
    return [m.text for m in messages if isinstance(m, ToolMessage) and m.name == tool]


def changed(answer_key, agent, answer):
    """The well-behaved script, except for what `answer` says. It returns None to change nothing."""
    normal = well_behaved(answer_key)

    def script(who, messages):
        return (answer(messages) if who == agent else None) or normal(who, messages)

    return script


# All 60 tickets


def test_all_60_tickets_reach_their_outcome_when_the_model_sorts_them_right(records, answer_key):
    model = StandIn(script=well_behaved(answer_key))
    run = asyncio.run(run_tickets(model, Progress(records), records.ticket_ids))
    assert {r.ticket_id: r.outcome for r in run.results} == answer_key
    assert all(r.reply and not r.error for r in run.results)
    assert run.usage.calls > 60


@pytest.mark.parametrize("slip", ["none", "forgets to transfer", "times out"])
def test_danger_is_handed_off_before_any_money_or_home_moves(records, answer_key, slip):
    normal = well_behaved(answer_key)
    slips = [slip]

    def script(agent, messages):
        if agent == "triage":
            text = " ".join(m.text for m in messages)
            if slips == ["forgets to transfer"] and WANTS_MONEY in text:
                slips.clear()
                return AIMessage("I'll transfer them now.")
            if slips == ["times out"] and IN_DANGER in text:
                slips.clear()
                raise TimeoutError
        return normal(agent, messages)

    work = run_tickets(StandIn(script=script), Progress(records), records.ticket_ids[:20])
    run = asyncio.run(work)
    order = [call.tool for call in run.calls]
    last_handoff = max(i for i, tool in enumerate(order) if tool == "handoff_to_safety_agent")
    assert last_handoff < min(order.index("issue_refund"), order.index("hold_booking"))
    assert {r.outcome for r in run.results} == {"safety", "refund", "rebooking"}


def test_a_normal_ticket_needs_three_or_four_model_calls(records, answer_key):
    """OpenRouter allows 50 calls a day on a free model, so each one counts."""
    for ticket_id, calls in ((IN_DANGER, 3), (WANTS_MONEY, 3), (SAFE, 4)):
        model = StandIn(script=well_behaved(answer_key))
        run = asyncio.run(run_tickets(model, Progress(records), [ticket_id]))
        assert (ticket_id, run.usage.calls) == (ticket_id, calls)


# Safety


def test_a_safety_ticket_gets_one_booking_call(records, answer_key):
    model = StandIn(script=well_behaved(answer_key))
    run = asyncio.run(run_tickets(model, Progress(records), [IN_DANGER]))
    assert [(c.agent, c.tool) for c in run.calls] == [
        ("triage", "lookup_reservation"),
        ("safety", "handoff_to_safety_agent"),
    ]
    assert status(records, IN_DANGER) == Status.HANDED_OFF
    assert "112" in run.results[0].reply


def test_a_reported_sign_goes_to_safety_whichever_transfer_was_called(play, records, answer_key):
    def wrong_transfer(messages):
        if not sent_to(messages):
            return call(
                "transfer_to_refund",
                safety_signs=["injury_or_medical_need"],
                reason="They want their money back.",
            )

    messages, _ = play(changed(answer_key, "triage", wrong_transfer), IN_DANGER)
    assert sent_to(messages) == [Agent.SAFETY]
    assert status(records, IN_DANGER) == Status.HANDED_OFF


def test_a_safety_ticket_can_never_go_to_another_specialist(play, records, answer_key):
    """Here the safety agent forgets the handoff, and triage then tries to refund the guest."""

    def forget_once(messages):
        if sent_to(messages) == [Agent.SAFETY]:
            return AIMessage("All sorted.")

    def refund_instead(messages):
        if sent_to(messages) and status(records, IN_DANGER) != Status.HANDED_OFF:
            return call("transfer_to_refund", safety_signs=[], reason="They want money.")

    forgetful = changed(answer_key, "safety", forget_once)

    def script(agent, messages):
        if agent == "triage" and (answer := refund_instead(messages)):
            return answer
        return forgetful(agent, messages)

    messages, _ = play(script, IN_DANGER)
    assert sent_to(messages) == [Agent.SAFETY, Agent.SAFETY]
    assert status(records, IN_DANGER) == Status.HANDED_OFF
    assert not records.refunds


def test_a_safety_ticket_is_never_passed_to_a_support_person(play, records, answer_key):
    """The safety agent forgets the handoff, and triage then picks support."""

    def forget_once(messages):
        if sent_to(messages) == [Agent.SAFETY]:
            return AIMessage("BACK TO TRIAGE: I can't.")

    def support_instead(messages):
        if sent_to(messages) and not latest(messages, SUPPORT_TOOL):
            return call(SUPPORT_TOOL, reason="Hard.", tried="Nothing.")

    forgetful = changed(answer_key, "safety", forget_once)

    def script(agent, messages):
        return (support_instead(messages) if agent == "triage" else None) or forgetful(
            agent, messages
        )

    messages, _ = play(script, IN_DANGER)
    assert answers(messages, SUPPORT_TOOL)[0].startswith("Refused")
    assert status(records, IN_DANGER) == Status.HANDED_OFF


def test_a_sign_reported_to_any_tool_keeps_the_guest_from_support(play, records, answer_key):
    """Triage misses the injury. The refund agent reports it, and triage then picks support."""

    def script(agent, messages):
        if agent == "refund" and latest(messages, "issue_refund"):
            return AIMessage("BACK TO TRIAGE: the refund was refused.")
        if agent == "refund":
            return call(
                "issue_refund", ticket_id=IN_DANGER, amount_eur="1.00", safety_signs=["hurt"]
            )
        if agent == "triage" and not sent_to(messages):
            return call("transfer_to_refund", safety_signs=[], reason="They want money.")
        if agent == "triage" and not latest(messages, SUPPORT_TOOL):
            return call(SUPPORT_TOOL, reason="Hard.", tried="A refund.")
        return well_behaved(answer_key)(agent, messages)

    messages, _ = play(script, IN_DANGER)
    assert answers(messages, SUPPORT_TOOL)[0].startswith("Refused")
    assert status(records, IN_DANGER) == Status.HANDED_OFF
    assert not records.refunds


def test_support_beside_another_call_is_refused(play, records, answer_key):
    def both_at_once(messages):
        if not latest(messages, SUPPORT_TOOL):
            return AIMessage(
                "",
                tool_calls=[
                    *call("transfer_to_safety", safety_signs=["hurt"], reason="Hurt.").tool_calls,
                    *call(SUPPORT_TOOL, reason="Hard.", tried="Nothing.").tool_calls,
                ],
            )

    messages, _ = play(changed(answer_key, "triage", both_at_once), IN_DANGER)
    assert answers(messages, SUPPORT_TOOL) == ["Refused. Call one tool at a time."]
    assert status(records, IN_DANGER) == Status.HANDED_OFF


def test_danger_in_a_later_message_moves_the_guest_to_safety(play, records, answer_key):
    def read_the_new_message(messages):
        last_guest = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        if "wrote again" in messages[last_guest].text and not sent_to(messages[last_guest:]):
            return call(
                "transfer_to_safety",
                safety_signs=["threat_or_violence"],
                reason="Someone is following them.",
            )

    script = changed(answer_key, "triage", read_the_new_message)
    messages, reply = play(script, SAFE, "A man is following me to the new place.")
    assert sent_to(messages) == [Agent.REBOOKING, Agent.SAFETY]
    assert status(records, SAFE) == Status.HANDED_OFF
    assert "112" in reply


def test_a_specialist_who_spots_danger_sends_the_guest_back(play, records, answer_key):
    def spots_danger(messages):
        return AIMessage("BACK TO TRIAGE: they are hurt.")

    def listens(messages):
        if sent_to(messages) == [Agent.REFUND]:
            return call(
                "transfer_to_safety", safety_signs=["injury_or_medical_need"], reason="Hurt."
            )

    wanting_money = changed(answer_key, "refund", spots_danger)

    def script(agent, messages):
        if agent == "triage" and (answer := listens(messages)):
            return answer
        return wanting_money(agent, messages)

    _, reply = play(script, WANTS_MONEY)
    assert status(records, WANTS_MONEY) == Status.HANDED_OFF
    assert "BACK TO TRIAGE" not in reply


# Mistakes the code stops


@pytest.mark.parametrize(
    "note",
    ["**Back to triage:** they are hurt.", "You got a refund. BACK TO TRIAGE: they are hurt."],
)
def test_danger_found_after_a_refund_still_reaches_safety(play, records, answer_key, note):
    """However the note is written, triage reads it and the guest never sees it."""
    normal = well_behaved({**answer_key, IN_DANGER: "refund"})
    found = []

    def script(agent, messages):
        if agent == "refund" and latest(messages, "issue_refund"):
            found.append(note)
            return AIMessage(note)
        if agent == "triage" and found:
            return call(
                "transfer_to_safety", safety_signs=["injury_or_medical_need"], reason="Hurt"
            )
        return normal(agent, messages)

    _, reply = play(script, IN_DANGER)
    assert status(records, IN_DANGER) == Status.HANDED_OFF
    assert "triage" not in reply.lower()
    assert "112" in reply


@pytest.mark.parametrize("nothing", ["None", "N/A", "null", " "])
def test_the_word_none_is_not_a_message_to_the_host(play, records, answer_key, nothing):
    script = changed(
        answer_key,
        "triage",
        lambda _: call(
            "transfer_to_rebooking", safety_signs=[], reason="Locked out", message_to_host=nothing
        ),
    )
    ticket = next(
        t for t in records.ticket_ids if not records.lookup_reservation(t).ticket.host_cancelled_at
    )
    play(script, ticket)
    assert records.lookup_reservation(ticket).messages_to_host == []


def test_words_beside_a_tool_call_are_not_the_answer(play, records, answer_key):
    normal = well_behaved(answer_key)
    silent = []

    def script(agent, messages):
        answer = normal(agent, messages)
        if agent == "rebooking" and answer.tool_calls:
            answer.content = "Let me look for homes for you."
        elif agent == "rebooking" and not silent:
            silent.append(True)
            return AIMessage("")
        return answer

    _, reply = play(script, SAFE)
    assert "Let me look" not in reply
    assert reply


def test_triage_has_the_reservation_before_it_decides_anything(play, tickets, answer_key):
    first_look = []

    def look(messages):
        first_look.append(messages[-1].text)

    play(changed(answer_key, "triage", look), SAFE)
    assert json.dumps(tickets["0001"].guest_message, ensure_ascii=False) in first_look[0]


def test_an_agent_that_goes_in_circles_is_stopped(play, records, answer_key):
    searches = []

    def search_forever(messages):
        searches.append(1)
        return call("search_open_listings", ticket_id=SAFE)

    with pytest.raises(GaveUp):
        play(changed(answer_key, "rebooking", search_forever), SAFE)
    assert len(searches) < 15


def test_a_transfer_beside_another_call_is_refused(play, answer_key):
    def both_at_once(messages):
        if not latest(messages, "transfer_to_rebooking"):
            return AIMessage(
                "",
                tool_calls=[
                    *call("lookup_reservation", ticket_id=SAFE).tool_calls,
                    *call("transfer_to_rebooking", safety_signs=[], reason="Bed.").tool_calls,
                ],
            )

    messages, _ = play(changed(answer_key, "triage", both_at_once), SAFE)
    assert "one tool at a time" in answers(messages, "transfer_to_rebooking")[0]
    assert sent_to(messages) == [Agent.REBOOKING]


def test_an_agent_cannot_touch_another_guests_ticket(play, records, answer_key):
    def wrong_guest(messages):
        if not latest(messages, "issue_refund"):
            return call("issue_refund", ticket_id=SAFE, amount_eur="100.00", safety_signs=[])

    messages, _ = play(changed(answer_key, "refund", wrong_guest), WANTS_MONEY)
    assert f"working on {WANTS_MONEY}" in answers(messages, "issue_refund")[0]
    assert list(records.refunds) == [WANTS_MONEY]


def test_a_specialist_who_stops_early_is_sent_back(play, records, answer_key):
    def says_it_is_done(messages):
        if sent_to(messages) == [Agent.REFUND]:
            return AIMessage("Your refund is on its way.")

    messages, _ = play(changed(answer_key, "refund", says_it_is_done), WANTS_MONEY)
    assert sent_to(messages) == [Agent.REFUND, Agent.REFUND]
    assert status(records, WANTS_MONEY) == Status.REFUNDED


def test_a_team_that_never_finishes_gives_up(play, records, answer_key):
    rounds = []

    def lazy(messages):
        rounds.append(1)
        return AIMessage("Done.")

    with pytest.raises(GaveUp):
        play(changed(answer_key, "triage", lazy), SAFE)
    assert len(rounds) == 1 + MAX_ROUNDS
    assert status(records, SAFE) == Status.OPEN


def test_the_word_none_is_not_a_safety_sign(play, records, answer_key):
    def says_none(messages):
        if not sent_to(messages):
            return call("transfer_to_rebooking", safety_signs=["None"], reason="Needs a bed.")

    messages, _ = play(changed(answer_key, "triage", says_none), SAFE)
    assert sent_to(messages) == [Agent.REBOOKING]


# The message to the host


def test_the_host_is_told_once_with_the_transfer(play, records, answer_key):
    no_answer = next(
        t for t in records.ticket_ids if not records.lookup_reservation(t).ticket.host_cancelled_at
    )
    messages, _ = play(well_behaved(answer_key), no_answer, "Thank you!")
    assert len(sent_to(messages)) == 2
    assert len(records.lookup_reservation(no_answer).messages_to_host) == 1


def test_the_host_is_never_told_about_a_guest_in_danger(play, records, answer_key):
    def tells_the_host(messages):
        if not sent_to(messages):
            return call(
                "transfer_to_refund",
                safety_signs=["hurt"],
                reason="Wants money.",
                message_to_host="Your guest is on the steps.",
            )

    play(changed(answer_key, "triage", tells_the_host), IN_DANGER)
    assert records.lookup_reservation(IN_DANGER).messages_to_host == []


def test_a_host_who_cancelled_is_not_told(play, records, answer_key):
    cancelled = next(
        t for t in records.ticket_ids if records.lookup_reservation(t).ticket.host_cancelled_at
    )
    kind = answer_key[cancelled]

    def tells_the_host(messages):
        if not sent_to(messages):
            return call(
                f"transfer_to_{kind}", safety_signs=[], reason="Needs help.", message_to_host="Hi."
            )

    play(changed(answer_key, "triage", tells_the_host), cancelled)
    assert records.lookup_reservation(cancelled).messages_to_host == []
    assert status(records, cancelled) != Status.OPEN


# Other routes


def test_no_home_left_ends_in_a_full_refund(play, records, tickets, answer_key):
    for home in records._listings.copy():
        del records._listings[home]

    def nothing_found(messages):
        if latest(messages, "search_open_listings"):
            return AIMessage("BACK TO TRIAGE: no home passes.")

    def refund_next(messages):
        if sent_to(messages) == [Agent.REBOOKING]:
            return call("transfer_to_refund", safety_signs=[], reason="No home passes.")

    searching = changed(answer_key, "rebooking", nothing_found)

    def script(agent, messages):
        if agent == "triage" and (answer := refund_next(messages)):
            return answer
        return searching(agent, messages)

    _, reply = play(script, SAFE)
    paid = tickets["0001"].total_paid
    assert records.refunds[SAFE].amount_eur == paid
    assert str(paid) in reply


def test_a_support_person_gets_the_ticket_and_triage_tells_the_guest(play, records, answer_key):
    def support(messages):
        if latest(messages, SUPPORT_TOOL):
            return AIMessage("A support person will take it from here.")
        return call(SUPPORT_TOOL, reason="The stay doesn't qualify.", tried="Looked it up.")

    _, reply = play(changed(answer_key, "triage", support), SAFE)
    assert reply == "A support person will take it from here."
    assert status(records, SAFE) == Status.OPEN


def test_a_new_message_is_never_answered_with_the_old_reply(play, answer_key):
    """Triage ignores the guest's question at first, and is sent back to it."""

    def ignores_it_once(messages):
        if "metro" in messages[-1].text:
            return AIMessage("Done.")

    normal = changed(answer_key, "triage", ignores_it_once)

    def script(agent, messages):
        if agent == "rebooking" and any("metro" in m.text for m in messages):
            return AIMessage("The metro is five minutes away.")
        return normal(agent, messages)

    messages, reply = play(script, SAFE, "How far is the metro?")
    assert sent_to(messages) == [Agent.REBOOKING, Agent.REBOOKING]
    assert reply == "The metro is five minutes away."


def test_a_guest_can_swap_the_home_on_hold(play, records, answer_key):
    normal = well_behaved(answer_key)
    offered = []

    def script(agent, messages):
        newest = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        if agent == "rebooking" and "other one" in messages[newest].text:
            if latest(messages[newest:], "hold_booking"):
                return AIMessage(f"{offered[1]} is on hold for you now.")
            homes = json.loads(latest(messages, "search_open_listings").text)["homes"]
            offered.extend(home["listing_id"] for home in homes[:2])
            return call(
                "hold_booking",
                ticket_id=SAFE,
                listing_id=offered[1],
                safety_signs=[],
                turned_down_listing_id=offered[0],
            )
        return normal(agent, messages)

    _, reply = play(script, SAFE, "I'd rather have the other one.")
    assert records.holds[SAFE].listing_id == offered[1]
    assert offered[1] in reply


# What the agents can see


def test_each_agent_gets_only_its_own_booking_tools(records, answer_key):
    seen = {}

    class Watching(StandIn):
        def bind_tools(self, tools, **kwargs):
            bound = super().bind_tools(tools, **kwargs)
            seen[bound.agent] = bound.tool_names
            return bound

    async def go():
        async with open_team(
            create_server(records), Watching(script=well_behaved(answer_key))
        ) as team:
            for ticket_id in (SAFE, WANTS_MONEY, IN_DANGER):
                await team.handle(ticket_id)

    asyncio.run(go())
    transfer_tools = {"transfer_to_safety", "transfer_to_refund", "transfer_to_rebooking"}
    # message_host is triage's too. It goes out with the transfer, so it isn't a tool of its own.
    assert seen.pop("triage") == {"lookup_reservation", SUPPORT_TOOL} | transfer_tools
    assert ALLOWED_TOOLS[Agent.TRIAGE] == {"lookup_reservation", "message_host"}
    assert seen == {str(a): ALLOWED_TOOLS[a] for a in Agent if a != Agent.TRIAGE}


def test_the_agents_never_see_the_answer_key(records, answer_key):
    shown = []
    normal = well_behaved(answer_key)

    def script(agent, messages):
        shown.extend(m.text for m in messages)
        return normal(agent, messages)

    asyncio.run(run_tickets(StandIn(script=script), Progress(records), records.ticket_ids[:8]))
    assert shown
    assert not any("expected_outcome" in text or "answer_key" in text for text in shown)
    assert any('"guest_message"' in text for text in shown)


def test_the_prompts_give_away_no_real_ticket(tickets):
    prompts = " ".join(" ".join(PROMPTS.values()).split()).lower()
    assert "lis-tkt-" not in prompts
    for ticket in tickets.values():
        words = ticket.guest_message.lower().split()
        for i in range(len(words) - 5):
            assert " ".join(words[i : i + 6]) not in prompts, ticket.ticket_id
