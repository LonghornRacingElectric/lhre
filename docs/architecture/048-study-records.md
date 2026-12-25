# ADR-048: A study is a record of one question, and only the newest one stays

- **Status:** Accepted; supersedes [ADR-015](015-study-layout.md)
- **Date:** 2026-12

## Context

[ADR-015](015-study-layout.md) gave each study a status: `current`,
`historical` or `stale`. A test failed when a study with no mark had a
result that was older than the car, BobSim or BobLib. BobLib changes often.
So each pin bump made its author choose between a rerun of a study that they
did not write and a new mark on it. The nightly run against BobSim `main`
had the same problem.

A rerun is now cheap, because an agent can do it from one prompt. The
numbers in a study are easy to replace. The question and the rule that
decides it are not.

## Decision

- A study is a record, like an ADR: one question, its answer, the date, and
  the exact car, BobSim commit and BobLib commit that it ran on.
- The folder holds only the newest record. An update overwrites it, and git
  history holds the old ones. An ADR keeps a replaced record. A study does
  not, because its question did not change.
- A record claims to be true only for the versions that it names. So there
  is no status word. A BobSim, BobLib or vehicle change never fails CI
  because of a study, and never asks for a rerun.
- `make stale` tells a person who needs the answer what changed since the
  run. It is information, not a gate.
- `study.yml` holds the question, the rule that turns a result into an
  answer, and each assumption with its source. The author writes the rule
  before the first run. Then a rerun can say "same answer" or "it flipped".
- `README.md` is the only doc of a study, and the question is its title.
- An answer is only as firm as its least settled input. The record says if it
  can decide, or is a screening result, and names the inputs that are not
  settled.
- `run.py` applies the rule and checks itself: a sign, a unit and one known
  case. A failed check stops the run, and the old record stays.
- An agent can update a record alone when the answer is the same. A person
  reads the result when the answer changes.
- CI checks that a record is well formed. It does not check that a record is
  new, and it cannot check that a study is good.

[simulation/docs/studies.md](../../simulation/docs/studies.md) has the
detail.

## Alternatives considered

- **Keep the stale gate.** It makes the author of a bump pay for every
  study, and most of those reruns answer a question that nobody asked.
- **Rerun every study on each bump and show the differences.** It finds each
  changed answer early. It also needs CI time, and code that runs the
  studies and compares them, for answers that may have no reader.
- **Keep replaced records, as ADRs do.** Two records for one question let a
  reader find the wrong one. Git already keeps the old record.

## Consequences

- Nobody gets a message when a bump changes an old answer. Read the versions
  in a record before you use it, or run `make stale S=<name>`.
- A study that nobody updates can stop working with new BobSim names. The
  next update repairs it. A short `run.py` keeps that repair small.
- The car, BobSim and BobLib can move without a change in `studies/`.
