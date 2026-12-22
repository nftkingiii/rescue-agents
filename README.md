# Rescue Agents

A team of AI agents for 60 guests who were locked out of their Lisbon stays on 16 November 2026. Each guest gets a new place, a refund or a live safety agent before midnight.

This is a Zero University course project. The guests and bookings are fictional.

## Start here

**[The ticket handling rules](specs/001-ticket-handling-rules/spec.md)** are the Stage 1 deliverable. The first section covers them in one minute.

| File | What it is for |
|---|---|
| [spec.md](specs/001-ticket-handling-rules/spec.md) | The rules: ticket types, which agent handles each, what goes to a human, when a ticket is solved |
| [ticket-sorting.md](specs/001-ticket-handling-rules/ticket-sorting.md) | All 60 tickets with their type and the reason |
| [plan.md](specs/001-ticket-handling-rules/plan.md) | How the rules become code, and what each later stage adds |
| [constitution.md](.specify/memory/constitution.md) | Five principles every stage has to follow |
| [policy.py](src/rescue_agents/policy.py) | The limits and tool permissions as Python |
| [aircover-rules.md](docs/aircover-rules.md) | The policy the rules are based on |

The documents follow the [GitHub Spec Kit](https://github.com/github/spec-kit) layout.

## The result so far

| Type | Tickets | Outcome |
|---|---|---|
| Rebooking | 34 | Rebooking card |
| Refund | 20 | Refund confirmation |
| Safety | 6 | Handoff to a live safety agent |

This is a manual sort, checked against the course's answer key, which was in the same file as the tickets. It shows the rules fit all 60 tickets. It isn't a score for the agents, which come in Stage 3.

## Run the tests

Needs Python 3.11 or later.

With [uv](https://docs.astral.sh/uv/):

```bash
uv run pytest
```

Or with pip:

```bash
python -m pip install pytest
python -m pytest
```

## Progress

- [x] Stage 1: ticket handling rules
- [ ] Stage 2: booking records
- [ ] Stage 3: agent team
- [ ] Stage 4: chat window
