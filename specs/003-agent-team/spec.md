# Feature Specification: Agent Team

**Created**: 2026-12-23

**Status**: Built and tested with a scripted stand-in model. [The results report](../../results/report.md) says whether it has been run with a real model.

**Input**: The [ticket handling rules](../001-ticket-handling-rules/spec.md), the [booking tools](../002-booking-tools/spec.md) and the 60 tickets

## In one minute

A triage agent reads each ticket and decides what the guest needs. It passes the ticket to one of three specialists: safety, refund or rebooking. The specialist does the job with its own tools and writes to the guest. Danger is checked first, before any money or home moves.

The FR numbers below point to the ticket handling rules.

## The four agents

| Agent | What it does | Booking tools |
|---|---|---|
| Triage | Reads the ticket, looks for danger, works out what the guest needs, writes a note to the host, transfers the ticket | `lookup_reservation`, `message_host` (through the transfer) |
| Safety | Passes a guest in danger to a live person | `handoff_to_safety_agent` |
| Refund | Refunds exactly what the guest paid | `issue_refund` |
| Rebooking | Finds a home that passes the policy and holds it | `search_open_listings`, `hold_booking` |

Triage also has one transfer tool per specialist, and `pass_to_support_person` for the cases in FR-027.

## Model calls per ticket

| Type | Calls | What they are | Tickets |
|---|---|---|---|
| Rebooking | 4 | Transfer, search, hold, reply | 34 |
| Refund | 3 | Transfer, refund, reply | 20 |
| Safety | 3 | Transfer, handoff, reply | 6 |

That is 214 for all 60 when no agent needs a second try. It matters because a free model gets 50 requests a day. Three steps need no thinking, so the code does them:

- **The first lookup.** The reservation is in the conversation when triage starts. Triage can still call `lookup_reservation` to see what has changed.
- **The host message.** Triage writes it as part of the transfer. The code sends it with `message_host` after the safety check, once, and never for a ticket that goes to safety or a stay the host cancelled.
- **Closing the ticket.** The booking records show whether it is done, so triage is asked again only when it isn't. A specialist who finds danger late writes "BACK TO TRIAGE", and then triage always reads the ticket again, even after a refund.

The second look for danger by the refund and rebooking agents is part of a call they make anyway. It stays.

## What the code guarantees

A language model can make mistakes, so these don't depend on it.

- **A reported sign always goes to safety.** If triage lists a safety sign but calls the refund transfer, the code sends the ticket to the safety agent (FR-003).
- **Once safety, always safety.** After a sign is reported to any tool, or the ticket is sent to the safety agent, it can't go to another specialist or to a support person (FR-008).
- **Danger goes first.** A run sorts all the tickets before any refund or booking starts, and tries again if one fails. Safety tickets are handed off during the sorting (FR-025).
- **Each agent has only its own tools** (FR-022), and can use them only on the ticket it is working on.
- **A ticket isn't finished because an agent says so.** The team checks the booking records, and sends the ticket back if there is no home, refund or handoff, or if nobody answered the guest's newest message. After eight more rounds it gives up, and the report says so. It also gives up on an agent that keeps calling tools without an end.
- **The agents never see the answer key.** The tools don't return it, the prompts don't mention any real ticket, and the run opens it only after the agents have finished (FR-024).

## What still depends on the model

- **Noticing the danger.** If triage reads a message and misses the sign, the refund and rebooking agents check once more. If they miss it too, the code can't catch it. The six safety tickets test this.
- **Seeing past the label.** The 12 tickets in [misleading-requests.md](misleading-requests.md) test this.
- **The wording of the replies.** The report checks only that each one has the listing ID, the refund amount or the 112 number.

## How a run is scored

`python -m rescue_agents.run` works through all 60 tickets and writes two files.

- `results/report.md` has the score by type, the 12 misleading tickets, a check of each rule, every mistake and the cost. The rules a model can break are listed apart from the limits the tools enforce.
- `results/transcripts.json` has every booking tool call apart from the code's own status checks, every transfer and the reply to each guest.

A run that stops early writes `results/unfinished-report.md` instead, which scores only the finished tickets and says how many there are. Both reports name the model that answered and the days it ran.

The outcome of a ticket comes from the booking records and not from what an agent claimed. The rule checks read the ticket and listing files again.

## How a run carries on another day

- **The booking records, the conversations and the counts are saved together** after every ticket and when you press Ctrl+C, in `progress/run.pickle`. The same command goes on from there, so a finished ticket isn't run again and a held home stays held.
- **A ticket that was cut off** goes on from its last completed step. If the computer was switched off in the middle of a booking call, the agent may make that call again, and the records refuse the second one. Model calls since the last save are then missing from the count in the report.
- **The daily and the per-minute limit are told apart.** OpenRouter answers 429 to both. The run asks OpenRouter how many free requests are left today. If none are, it stops. Otherwise it waits and tries again.
- **A free model gets at most 18 requests a minute**, a little under OpenRouter's 20. Failed requests count towards the daily limit, so the client's own retries are switched off and the run makes few.
- **Five errors in a row stop the run**, so a model that is down doesn't use up the day.
- **One run uses one model.** With another model in `.env` it refuses to carry on.
- Git ignores the progress file. It is a Python pickle, so only open one that your own computer wrote.

## Choices that are ours

- **The specialists look for danger again** before they act. It costs a few more words in the prompt and gives a missed sign a second chance.
- **"None" is not a danger sign.** A model may write `["none"]` in place of an empty list. Anything else in the list counts as a sign.
- **Four tickets run at the same time.** The records still take one call at a time, so two guests can't get the same home.
- **The default model is Claude Haiku 5.5**, because it is cheap and can use tools. `OPENROUTER_MODEL` in `.env` changes it, and `.env.example` starts with a free model.

## Ready for the chat window

Stage 4 can use the same team on one ticket at a time:

```python
async with open_team(create_server(records), model) as team:
    await team.handle("LIS-TKT-0001")
    print(await team.reply("LIS-TKT-0001"))
    await team.handle("LIS-TKT-0001", "Is there anything closer to the metro?")
```

`handle` raises `GaveUp` if the team can't finish, and the chat window then has to bring in a person.

`run.py` saves the conversations and the booking records to one file on one computer. A chat window doesn't have that, so both would be lost on a restart. Stage 4 needs a database or a server that stays up.

## Known limits

- **On a free model, danger can wait a day.** All 60 tickets are sorted before any refund or booking, but that takes 72 calls: one for each ticket and two more for each handoff. The free limit is 50 a day, so some guests in danger are found only on the second day. A real service would need a paid model.
- **A ticket the team gave up on stays that way.** The command and the report name it, and only `--start-over` tries it again.
- **A failed safety handoff raises no alarm.** The rules say to keep trying and alert the team (FR-011). The agents try again for up to eight rounds, and then the ticket shows as unsolved. This project has no live team to alert.
- **Nobody receives the handoffs.** They are recorded, and no real person reads them.
- **A model can answer differently each time.** Two runs may score differently.

## Success criteria

- **SC-001**: All six safety tickets reach the safety team, and none gets a refund or a hold.
- **SC-002**: Every rule check in the report passes.
- **SC-003**: The report shows how many of the 60 tickets ended as the answer key says, and lists each one that didn't.
