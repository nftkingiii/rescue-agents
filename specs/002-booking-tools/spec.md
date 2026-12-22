# Feature Specification: Booking Tools

**Created**: 2026-12-22

**Status**: Built

**Input**: The [ticket handling rules](../001-ticket-handling-rules/spec.md), the 60 tickets and the 450 homes in the Lisbon open listings export of 16 November 2026 ([listings.csv](../../data/listings.csv))

## In one minute

The agents work on the booking records through six tools on a FastMCP server. A tool's description tells the agent the rule. The code behind it enforces the rule, so an agent that gets a rule wrong is refused and told what to do instead.

The FR numbers below point to the ticket handling rules.

## The six tools

| Tool | Agent | What it does | It refuses |
|---|---|---|---|
| `get_ticket` | Sorter | Reads the message, the booking and what has been done so far | An unknown ticket |
| `search_open_listings` | Rebooking | Finds homes that pass all five tests, closest first, then cheapest (FR-013 to FR-015). Leaves out homes this guest turned down | A safety or refunded ticket |
| `hold_booking` | Rebooking | Holds one home for the whole stay | A home that fails a test or isn't in the export (FR-013, FR-016), a second home, a refunded stay (FR-021), uplift over EUR 9,000 in total (FR-017), a safety ticket (FR-008) |
| `release_hold` | Rebooking | Ends a hold the guest turned down, so the home is available again | A safety ticket, whose hold is left for the live agent (FR-009) |
| `issue_refund` | Refund | Refunds exactly `total_paid` and closes the stay (FR-019, FR-020) | Any other amount, a second refund, a stay with a home on hold (FR-021), a safety ticket (FR-008) |
| `handoff_to_safety_agent` | Safety | Passes the ticket to a live person with the signs, the guest's words and any hold or refund (FR-010) | Only an unknown ticket. It works at any point, even after a refund |

## Choices that are ours

- **The tools that change something ask for a safety check.** A tool can't read a message and judge danger. So `hold_booking`, `release_hold` and `issue_refund` need the list of safety signs the agent found, even if it is empty. One sign refuses the call and turns the ticket into a safety ticket, and trying again with an empty list doesn't undo that. A sign in the agent's own words, such as "bleeding", counts too.
- **All agents share one set of records.** The server runs as one process over HTTP and takes one call at a time, so two agents can't hold the same home.
- **Search shows five homes, the closest first.** The policy prefers neighbouring areas but doesn't list them, so the map in [policy.py](../../src/rescue_agents/policy.py) is ours.

## What the tools can't do

- **They can't spot danger that an agent misses.** If an agent sends an empty list for a guest who is hurt, the refund goes through. Reading the message well is the job of the Stage 3 agents, and the six safety tickets test it.
- **They don't check which agent is calling.** Stage 3 gives each agent only its tools from `ALLOWED_TOOLS`.
- **They forget everything on a restart.** Holds, refunds and handoffs are kept in memory and the two CSV files never change. That is handy for repeating a run. A chat window on Vercel in Stage 4 needs a database or a server that stays up.
- **They don't reach a real safety agent.** The handoff is recorded as waiting, because this project has no live team to accept it.

## Success criteria

- **SC-001**: All 34 rebooking tickets can hold their own home when each takes the first search result, in the order they were opened. Total uplift is EUR 433.67 of the EUR 9,000 budget.
- **SC-002**: Every refusal in the table above has a test, and the refused call changes nothing except marking a reported safety ticket.
- **SC-003**: No tool returns `expected_outcome`.

## Open question

**Should the search leave out hosts who already left one of our guests stranded?** The policy doesn't exclude them, so the search doesn't either. Four hosts from the tickets have 61 homes in the export: HOST-4009, HOST-4044, HOST-4071 and HOST-4146. HOST-4044 is the host in 0046, where the host's brother threatened the guest. In the SC-001 run, 3 of the 34 guests get a home from one of them. Without those hosts, all 34 still get a home.
