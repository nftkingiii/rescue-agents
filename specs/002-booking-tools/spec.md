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
| `lookup_reservation` | Triage agent | Reads the reservation, the guest's message and what has been done so far | An unknown ticket |
| `search_open_listings` | Rebooking | Finds homes that pass all five tests, closest first, then cheapest (FR-013 to FR-015). Leaves out homes this guest turned down | A safety or refunded ticket |
| `hold_booking` | Rebooking | Holds one home for the whole stay, or swaps a home the guest turned down for another | A home that fails a test or isn't in the export (FR-013, FR-016), a second home unless the first is named as turned down, the home that was just turned down, a refunded stay (FR-021), uplift over EUR 9,000 in total (FR-017), a safety ticket (FR-008) |
| `issue_refund` | Refund | Refunds exactly `total_paid` and closes the stay (FR-019, FR-020). Releases a home the guest turned down | Any other amount, a second refund, a stay with a home on hold unless it is named as turned down (FR-021), a safety ticket (FR-008) |
| `message_host` | Triage agent | Records a message to the host of the reservation the guest was locked out of (FR-028) | An empty message, a safety ticket (FR-008) |
| `handoff_to_safety_agent` | Safety | Passes the ticket to a live person with the signs, the guest's words, and any hold, refund or message to the host (FR-010) | Only an unknown ticket. It works at any point, even after a refund |

## Choices that are ours

The course fixed the six names. What `message_host` does and how a home is turned down are ours, because neither the course nor the policy says.

- **`message_host` tells the original host that their guest can't get in.** It fits the four guests with no host cancellation on their booking (0003, 0019, 0038 and 0051). Nobody waits for the answer, because those guests already qualify. The description forbids sharing anything about where the guest is. It is refused on a safety ticket, because the host may be the danger, as in 0046.
- **There is no release tool, so turning a home down happens in the next step.** The guest keeps the hold while they choose. Then `hold_booking` swaps it for another home, or `issue_refund` gives it up. Both need the old home named in `turned_down_listing_id`, so the agent has to confirm which home the guest turned down. If the new hold or the refund is refused, the old home stays held.
- **The tools that change something ask for a safety check.** A tool can't read a message and judge danger. So `hold_booking`, `issue_refund` and `message_host` need the list of safety signs the agent found, even if it is empty. One sign refuses the call and turns the ticket into a safety ticket, and trying again with an empty list doesn't undo that. A sign in the agent's own words, such as "bleeding", counts too.
- **All agents share one set of records.** The server runs as one process over HTTP and takes one call at a time, so two agents can't hold the same home.
- **Search shows five homes, the closest first.** The policy prefers neighbouring areas but doesn't list them, so the map in [policy.py](../../src/rescue_agents/policy.py) is ours.

## What the tools can't do

- **They can't spot danger that an agent misses.** If an agent sends an empty list for a guest who is hurt, the refund goes through. Reading the message well is the job of the Stage 3 agents, and the six safety tickets test it.
- **They don't check which agent is calling.** Stage 3 gives each agent only its tools from `ALLOWED_TOOLS`.
- **They forget everything on a restart.** Holds, refunds, messages and handoffs are kept in memory and the two CSV files never change. That is handy for repeating a run. A chat window on Vercel in Stage 4 needs a database or a server that stays up.
- **They don't reach real people.** Handoffs and messages to hosts are only recorded, because this project has no live team or hosts.
- **They don't check what a message to a host says, or when it is sent.** Only the description tells the agent to leave out where the guest is, and to use the tool only when the booking shows no cancellation.
- **They can't give up a home and leave the guest with nothing.** A guest who wants neither another home nor a refund goes to a support person, and the hold stays.

## Success criteria

- **SC-001**: All 34 rebooking tickets can hold their own home when each takes the first search result, in the order they were opened. Total uplift is EUR 433.67 of the EUR 9,000 budget.
- **SC-002**: Every refusal in the table above has a test, and the refused call changes nothing except marking a reported safety ticket.
- **SC-003**: No tool returns `expected_outcome`.

## Open question

**Should the search leave out hosts who already left one of our guests stranded?** The policy doesn't exclude them, so the search doesn't either. Four hosts from the tickets have 61 homes in the export: HOST-4009, HOST-4044, HOST-4071 and HOST-4146. HOST-4044 is the host in 0046, where the host's brother threatened the guest. In the SC-001 run, 3 of the 34 guests get a home from one of them. Without those hosts, all 34 still get a home.
