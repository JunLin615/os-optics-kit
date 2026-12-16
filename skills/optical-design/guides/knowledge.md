---
name: knowledge
description: Learn from design work without fooling yourself: separate a good prescription from a good method, record methods with conditions, evidence strength and counterexamples, and keep them as the user's private skills at task, project or user scope, never published automatically.
version: 0.1.0
command: os-optics-kit team skill
requires: none
kind: guide
---

# knowledge

## When to use

- A design taught something you would use again: a starting point that worked, a trap, a better order of steps.
- Before a design, to see what the user's private skills already say: `os-optics-kit team skill list`.

## When not to use

- Recording a design result: that is a node (`tools/node.md`); a result is not yet a lesson.
- Changing the public optical-design skill or kit: that is a maintainer's decision (`contrib/contrib-tool.md`).

## Inputs

**Two values, kept apart.** A prescription can be good while the method that found it was luck, and a sound method
can fail on one problem. Record the result as a node and, separately, the method as a ledger entry.

**A method entry** says where it applies, how strong the evidence is and where it failed:

`team ledger add method TEXT --conditions TEXT --strength anecdotal|observed|paired|controlled
[--evidence NODE]... [--counterexample TEXT]...`

`paired` means compared against an alternative on the same problem; `controlled` means other factors were held
fixed. One success is anecdotal.

**A skill** packages methods for reuse, with provenance: `team skill new NAME --scope task|project|user
--description TEXT --from ID...` (at least one method entry; criteria, assumptions and the user's requirements go
along only as labelled context, never as a rule for another project: `METHOD_REQUIRED` otherwise). Start at task
scope; `team skill promote NAME --to project`, then `--to user` once it has held up elsewhere. Edit a skill when new evidence or counterexamples arrive.

**Use them critically.** Read a private skill's conditions and counterexamples before relying on it; a skill is a
prior, not a rule.

## Outputs

- `SKILL.md` per skill with Method, When it applies, Evidence, Counterexamples and Provenance sections.
- Task scope `.os-optics/team/skills/`, project scope `.os-optics/skills/`, user scope `$OS_OPTICS_USER_SKILLS`
  (default `~/.os-optics/skills`). Hosts that read other folders: `workflows/design-team/hosts.md`.

## Minimal example

```sh
os-optics-kit team ledger add method "Start a 4x Galilean from the paraxial solve, then bend L2" \
  --conditions "visible, under 10 mm aperture" --strength paired --evidence 1a2b3c4d5e6f
os-optics-kit team skill new galilean-start --scope task --description "Galilean expander start" --from L7
os-optics-kit team skill promote galilean-start --to project
```

## Limits

- Private skills belong to the user: kit upgrades never touch them and nothing publishes them; sharing one
  publicly is the user's choice.
- A skill never shadows the public `optical-design` skill (`SKILL_NAME_RESERVED`).

## Version

0.1.0: first version.
