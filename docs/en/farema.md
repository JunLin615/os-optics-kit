# FAREMA experimental controls

The default autonomous design team has all components available. The lead still decides how much help a task
needs. A switch enables a capability. Only a trace can establish that it ran. A user's explicit decisions,
the user-directed mode, tool permissions and physical pass criteria retain their meaning.

## Run one condition

Use a fresh workspace and a fresh host process for each assignment. Start from this checkout. Set
`OS_OPTICS_FAREMA` to the **contents** of a UTF-8 JSON object before starting the host. A file in a project
never activates a trial on its own. Previewing a file or reading the active receipt does not change settings.

```powershell
os-optics-kit mode farema --config docs/farema/L3.json
$env:OS_OPTICS_FAREMA = Get-Content -Raw -Encoding utf8 docs/farema/L3.json
os-optics-kit mode farema
os-optics-kit mode
# Launch the matching host from this shell. After the run, clear the override.
Remove-Item Env:OS_OPTICS_FAREMA
```

```sh
export OS_OPTICS_FAREMA="$(cat docs/farema/L3.json)"
os-optics-kit mode farema
# Launch the matching host here.
unset OS_OPTICS_FAREMA
```

| Assignment | Delegation | First mission judgement |
| --- | --- | --- |
| [L0](../farema/L0.json) | Single agent. Parallel numerical tools remain available. | None |
| [L1](../farema/L1.json) | Conventional helpers share notes and may perform ordinary technical checks. | No FAREMA review |
| [L2](../farema/L2.json) | Full FAREMA | Mission and raw evidence first |
| [L3](../farema/L3.json) | Same as L2 | Team record and lead focus available immediately |

Use the same brief, input bytes, tools, budget, reviewer roles and number of judgements for L2 and L3.
If using `review start --inputs DIR`, put all historical inputs for the full-history arm in that initial view.
The Kit supplies the ledger, including superseded entries, routes and focus. Private chat and unrecorded files
are outside it. Both arms require an initial submission, a history read and a final submission by the reviewer.
`history_at_start` describes disclosure. `independent` still tests actual reviewer identity and sequence.
Keep a separate trace of actual interventions and user input. An enabled reviewer may never have run.

## Change one field

Copy L2 and change one key, or supply a partial object such as `{"optical_review":false}`. Missing keys use
L2 defaults. Unknown or repeated keys, invalid JSON, numbers used as booleans and unsupported names fail.
Consult `effective` in the receipt. `off` and `conventional_ma` mask every team component, leaving
`unattended` independent. Both retain the ordinary optical tools and the design tree.

| Field | Default | Effect of changing it |
| --- | --- | --- |
| `unattended` | `true` | `false` permits questions from the lead. Helper capabilities and sandbox permissions stay unchanged. |
| `team_arch` | `"farema"` | `"off"` or `"conventional_ma"` selects the corresponding control above. |
| `role_isolation` | `true` | `false` shares optical context and relaxes the host's board and dispatch restrictions. Mission timing is separate. |
| `secretary_handoff` | `true` | `false` removes secretaries and written handoffs. A persistent mandate can still be reassigned. |
| `task_persistence` | `true` | `false` limits a task to one recorded instance. Its evidence survives for audit. |
| `optical_review` | `true` | `false` removes optical staff review. |
| `mission_review` | `"staged"` | `"off"` removes mission review. `"full_history"` moves disclosure to the start. |
| `host_guard` | `true` | `false` suppresses team reminders and automatic review starts. Stop, authorization, isolation and question policies remain independent. |
| `method_inheritance` | `true` | `false` keeps method evidence in the journal but out of briefings and ledger lists. Kit private skills and the host's private project provider are unavailable. |

## Reproduce a run

Keep the `mode farema` receipt, the mode, host and Kit versions and the actual session traces. The digest is
SHA-256 over the UTF-8 effective object with keys sorted and no whitespace. The first team event stores the
requested and effective condition. An experiment needs its own team journal. Restore the matching override
to inspect it. A review packet binds its effective digest into the existing evidence chain.

The Kit governs the team commands, briefs and records. The matching OS Optics Harness enforces host-side
delegation, questions and corrective actions. Another host must implement its own tool controls. For an
experiment use a clean profile without unrelated private skills, user presets or previous conversations.
These controls do not prevent arbitrary file reads, manual copying, external programs or model memory.
A control, skipped review or missing intervention is never a waiver or positive evidence of a review.
