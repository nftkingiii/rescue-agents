# Implementation Plan: Ticket Handling Rules

**Branch**: `001-ticket-handling-rules` | **Date**: 2026-12-22 | **Spec**: [spec.md](./spec.md)

## Summary

Stage 1 turns the parts of the spec that need no judgement into plain Python, with tests. Reading a guest's message needs judgement, so that is left to the agents in Stage 3.

## Technical Context

**Language/Version**: Python 3.11 or later

**Primary Dependencies**: None in Stage 1. FastMCP comes in Stage 2. LangGraph, langgraph-supervisor and langchain-mcp-adapters come in Stage 3.

**Storage**: CSV files in `data/`

**Testing**: pytest

**Project Type**: Python package

**Constraints**: Money uses `Decimal`, so EUR 132.00 and EUR 132.01 are never confused

**Scale/Scope**: 60 tickets now, 450 open listings from Stage 2

## Constitution Check

| Principle | How this plan keeps it |
|---|---|
| Safety first | `choose_type` checks safety before it looks at what the guest wants |
| Policy sets the limits | Each limit is one named constant in `policy.py` |
| Limits live in code | `policy.py` holds them, and the booking tools call it |
| Only the tools it needs | `ALLOWED_TOOLS` lists the tools for each agent |
| Answer key out of reach | It sits in `tests/data/`, and `load_tickets` refuses a file that contains it |

## Project Structure

```text
.specify/memory/constitution.md    principles for the whole project
specs/001-ticket-handling-rules/
├── spec.md                        the ticket handling rules
├── plan.md                        this file
└── ticket-sorting.md              all 60 tickets with type and reason
docs/aircover-rules.md             the policy, as provided
data/tickets.csv                   the 60 tickets, without the answer key
src/rescue_agents/
├── policy.py                      the rules as code, with each limit as a constant
└── tickets.py                     loads the tickets
tests/
├── data/answer_key.csv            expected type per ticket, for scoring only
├── test_policy.py                 limits and tool permissions
├── test_sorting.py                the 60-ticket table against the answer key
└── test_tickets.py                loading and data checks
```

## What the later stages add

| Stage | Adds | Uses from here |
|---|---|---|
| 2. Booking records (done, see [002-booking-tools](../002-booking-tools/spec.md)) | FastMCP server with the six tools, a running uplift total, and a record of what is held or refunded | `failed_tests`, `check_refund`, `uplift` and `ALLOWED_TOOLS`, so the tools refuse a call that breaks a rule |
| 3. Agent team (built, see [003-agent-team](../003-agent-team/spec.md)) | A triage agent and three specialist agents, and the route to a support person | `ALLOWED_TOOLS`, the safety signs, and the answer key for scoring |
| 4. Chat window | A web page on Vercel | The three outcomes: rebooking card, refund confirmation, handoff |

**Keep the score honest in Stage 3:** the spec and `ticket-sorting.md` name real tickets and their answers. Write the agents' prompts from the rules, and don't paste either file into them.
