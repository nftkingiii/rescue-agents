# Rescue Agents Constitution

These principles apply to every stage of the project. If a plan or a piece of code breaks one, the plan or the code changes.

## Core Principles

### I. Safety first (NON-NEGOTIABLE)
Every guest message is checked for danger before anything else. A guest in danger, or who might be, goes to a live person. No refund or booking happens first.

### II. Policy sets the limits
Refund caps, the price ceiling and the uplift budget come from the AirCover policy. Agents can't raise them, and neither can a guest's message.

### III. Limits live in code
A prompt can be ignored or misread, so every hard limit is also enforced in Python and in the booking tools.

### IV. Each agent gets only the tools it needs
The refund agent can't hold a home. The rebooking agent can't issue a refund. The safety agent can only hand off.

### V. The answer key stays out of reach
`expected_outcome` is used to score the agents. It never appears in anything an agent reads.

## Development Workflow

The spec is written before the code. When a rule becomes code, it gets a test. A change to a rule starts in the spec, then the code, then the test.

## Governance

The AirCover policy wins over the spec, and the spec wins over the code. Choices the policy doesn't cover are marked "ours" in the spec.

**Version**: 1.0.0 | **Ratified**: 2026-12-22 | **Last Amended**: 2026-12-22
