# Simulation docs

Detail for people and coding agents who work in `simulation/`. Start with
[../README.md](../README.md).

## Pages

- [Studies](studies.md): what a good study is, and how to add or update one.
- [BobSim](bobsim.md): the tiers, how long they take, and the pin.
- [FMU](fmu.md): build an identified full-vehicle artifact for autonomy.
- [Tests](tests.md): what `make test` checks, how to add a test, and the CI job.
- [Anti records](anti-paths.md): anti-dive and anti-squat by force path, and their status.

## Skills

A skill is a step-by-step procedure for one task. Agents read the matching
skill before they start. People can follow them too.

| Skill | Use it to |
| ----- | --------- |
| [study](skills/study/SKILL.md) | Answer an engineering question with a study, or update one |
| [run-bobsim-target](skills/run-bobsim-target/SKILL.md) | Run a BobSim evaluation, envelope or sweep |
| [edit-vehicle](skills/edit-vehicle/SKILL.md) | Change a parameter in `vehicle/vehicle.yml` |
| [bump-bobsim](skills/bump-bobsim/SKILL.md) | Move the BobSim submodule to a new commit |
| [bobsim-boundary](skills/bobsim-boundary/SKILL.md) | Keep lhre code apart from BobSim and work across the line |
| [orchestrate-subagents](../../docs/skills/orchestrate-subagents/SKILL.md) | Plan and run study work as a team of subagents |
