# Agent Swarm Theatre

Crazy Concepts #5: watch a multi-agent build live — real tasks, real mistakes, real fixes.

A coordinator plans a small build, programmatic builder agents write code in separate processes, a checker runs real tests, and when a test fails the theatre shows the mistake, the diagnosis, the fix, and the retest. Every moment on stage comes from a structured event log written during the actual execution.

> Status: scaffold. The full README, recorded shows, screenshots and live gallery land with the integration pull request.

## Honest labels

- Agents are deterministic programmatic workers. No LLM is required.
- Failures come from real code/test interaction, never scripted theatre.
- See `CONTRACT.md` for the binding event schema and slice contract.

## Licence

MIT.
