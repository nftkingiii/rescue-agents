# The agent team build prompt

Written by Claude for Chinedu. It sets out the instructions the agent team in this repo was built to, in a form that can be given to Claude Code. The team's own prompts, which the four agents read, are in [prompts.py](../../src/rescue_agents/prompts.py).

---

Build the Stranded guest support agent team in this repo and make it run on all 60 guest tickets.

**Read first**

- `specs/001-ticket-handling-rules/spec.md`: the ticket handling rules. They decide everything below.
- `specs/002-booking-tools/spec.md`: the six booking tools, which already work.
- `src/rescue_agents/policy.py`: which agent may use which tool.

**Build four agents** with LangGraph and langgraph-supervisor

1. **Triage** gets each ticket with its reservation already looked up. It checks for danger first, then works out what the guest needs, and transfers the ticket to one specialist, with a note for the host if the guest can't get in.
2. **Safety** calls `handoff_to_safety_agent` and tells the guest that a person is taking over.
3. **Refund** calls `issue_refund` for exactly what the guest paid.
4. **Rebooking** searches with `search_open_listings`, holds one home with `hold_booking` and sends the guest its details.

Connect them to the existing FastMCP server with langchain-mcp-adapters. Give each agent only its own tools. Run the model through OpenRouter.

**Watch for requests that mislead**

- Decide from `guest_message`. `guest_requested` is only a label.
- A guest who asks for money or a call may be hurt, followed, alone or under 18. One sign of danger makes it a safety ticket.
- Anger, a figure of speech, children in the party or a request for a call are not danger by themselves.
- A guest who asks a question or hasn't decided needs a home on hold, because a refund can't be undone.

**Rules the code must enforce, whatever the model says**

- A ticket with a reported safety sign goes to the safety agent, even if triage called another transfer.
- A ticket that was ever a safety ticket never reaches refund, rebooking or a support person.
- Every ticket is sorted, and anyone in danger handed off, before any refund or booking starts.
- An agent can use its tools only on the ticket it is working on.
- A ticket is finished only when the booking records show a home, a refund or a handoff, and the guest's newest message has an answer. The one exception is a safe guest passed to a support person.
- The host is told only after the safety check, never on a safety ticket.
- A run that stops early keeps what it has, marked as unfinished.

**Make it work on a free model**

- A free OpenRouter model allows 20 requests a minute and 50 a day, and failed requests count. Stay under the first and stop cleanly at the second, saying how many tickets are done and when to come back.
- Save the booking records and the conversations together after every ticket. The same command carries on, never repeats a finished ticket and never gives a home out twice.
- Do in code what needs no thinking: the first lookup, sending the host message, and checking whether a ticket is done.
- Refuse to mix two models in one run. The report names the model, the days it ran and how many tickets are done.
- A paid model works with the same command, without the waiting.

**Keep the score honest**

- The agents must never see `expected_outcome` or the answer key. Don't put real tickets in their prompts.
- Take the outcomes from the booking records, not from what the agents say.
- Test with a scripted stand-in model. Never save its results as if they came from a real run.

**The key**

- Read `OPENROUTER_API_KEY` from `.env`, which git ignores. Commit a `.env.example` with the key left empty. Never print the key.

**Deliver**

- One command that runs all 60 tickets and saves `results/report.md`: the score by type, the misleading tickets, a check of each rule, every mistake and the cost.
- The same command with ticket numbers, for a cheap trial on a few tickets.
- A way to handle one ticket and the guest's next messages, because the chat window will use this team.
- Tests for every rule above.
