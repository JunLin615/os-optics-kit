# How work is organised: requirements, solutions, nodes

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/requirements-and-solutions.md)

OS Optics keeps a record of design work as it happens. The record is built for two readers. A person wants a short
answer: what was asked for, which ways of answering it were tried, which one won, and what the key results are. An
assistant, or several of them working at once, needs the complete history: every result, where it came from, and a
way to check it. Both read the same record, the design tree. This page explains how it is organised.

## The words

| Word | 中文 | What it is |
| --- | --- | --- |
| Workspace | 工作区 | One working folder. It can hold any number of requirements. |
| Requirement | 需求 | What is to be designed, with a short name and a full statement. It owns one design tree and is the root of that tree. |
| Solution | 方案 | One way of answering the requirement: a named line of work. It starts from the requirement itself or from any node of another solution, and it is active, abandoned or chosen. |
| Node | 节点 | One recorded state of a solution: the design file, its metrics, the evidence behind them, and the node it came from. Every finished run makes one. |
| Milestone | 里程碑 | A node marked as worth a person's attention: a baseline, an accepted change, a delivery. |
| In progress | 进行中 | Runs of a solution that have not finished yet. |
| Conversation | 对话 | Who did the work. A conversation works on one requirement and one solution at a time. It is a label on the record, not a place where records live. |

"Design" keeps its everyday meaning: the optical design held in a file or in a node. Earlier versions also called
the container a "design"; that container is now the requirement. A "branch" or "variant" of earlier versions is
now a solution.

## An example

A requirement with two main solutions, each refined further. This is what a person sees: the milestones, with
everything else folded away.

```text
Requirement: 780 nm 2x beam expander, 3 mm input, shortest length
├─ Solution A    abandoned: "length floor reached"     2 milestones · 31 nodes
│   ├─ Solution A1    active                           1 milestone  · 12 nodes
│   └─ Solution A2    abandoned                        0 milestones ·  7 nodes
└─ Solution B    chosen                                3 milestones · 58 nodes
    ├─ Solution B1    active                           1 milestone  · 20 nodes
    └─ Solution B2    active · 2 runs in progress      2 milestones · 44 nodes
```

An assistant reads the same tree in full: 172 nodes, each with its parent, its metrics and the hashes of its
evidence.

## What is recorded, and when

- **Every finished run is a node.** When a run finishes with a result, whether its targets are met or not, it is
  recorded as a node of the solution being worked on, after that solution's newest node. Nobody has to remember
  to save it. A failed or stopped run is not a node; it stays visible as a run. Running the same design again
  adds nothing. A study (a sweep, a sensitivity or tolerance study, a zoom study, an optimization) is one node
  for its result, not one node per sample.
- **A milestone is a mark.** A node that was committed on purpose is a milestone. A node that a run left by itself
  becomes one when somebody marks it. A mark can be withdrawn.
- **A solution has a status.** Active, abandoned (with the reason, and with every node kept), or chosen. At most
  one solution of a requirement is the chosen one.
- **A delivery is a mark too.** The node that was handed over carries a delivery mark.
- **Nothing is rewritten.** Nodes never change. Statuses and marks are added beside the tree, so the history of a
  decision stays readable.

## What the tree panel shows

The tree panel of the Viewer shows the summary first.

- At the top, the requirement: its name, its statement and its state.
- Under it, the solutions. Each shows its title (or its name), its status, how many nodes and milestones it has,
  when it was last worked on and its newest metrics. A solution that started from a node of another solution hangs
  under that solution.
- Under a solution, its milestones. The other nodes are folded into one line, "N nodes", which opens in place.
- The chosen solution and the path to it are highlighted. Abandoned solutions are dimmed and folded.
- A node is labelled with its solution and its position in it, such as `b2·3` for the third node of solution `b2`,
  followed by its message. The long identifier is in the node's detail view.
- Runs in progress show on the solution they belong to.

The page's tabs follow the same structure: one per solution. A file that two solutions run is shown on each
solution's tab with that solution's own versions. A run that names no solution, such as one from an earlier
version, is still grouped by its file.

The scope control offers "Current requirement" and "Whole workspace". "This conversation only" is a filter on
what is listed. The whole-workspace view shows one card per requirement, with its solutions and their state;
opening a card shows that requirement.

## Conversations

A conversation is bound to one requirement and one solution at a time. In the OS Optics app the assistant sets
and changes that binding with the app's `requirement` tool. Its actions are `current`, `list` and `show` (which
only read), `new`, `continue`, `solution`, `derive` and `rename`.

- The first conversation in an empty workspace gets a new requirement when it first writes something. It is
  named from your first message; the assistant can give it a better name and the full statement (`rename`).
- A new conversation in a workspace that already has requirements chooses before it writes: it continues one of
  them (`continue`) or starts a new one (`new`, with a name and a statement). Until it has chosen, the app
  refuses its writes; reading is never refused, so the assistant can look at the requirements first. It decides
  from your words and the record. Taking an existing requirement up again is the normal case, because a task
  outlives the conversation that started it. When your message does not settle which one is meant, the assistant
  asks you in User-Directed mode, and you can also choose in the workbench; in Autonomous mode it continues the
  requirement you mean, or else starts a new one.
- Continuing lands in the same tree. If another conversation is working on that requirement at the moment, this
  conversation gets a solution of its own, started from the other's newest node, and the other conversation
  keeps its solution: two conversations never write one solution.
- To try an alternative, the assistant starts a solution (`solution`), from where it is, from the requirement or
  from any node. A solution's name follows the Kit's rule for names (lowercase letters, digits, `.`, `_` and
  `-`); a name the Kit would refuse is refused by the app too.
- A helper that the assistant starts works on its lead's requirement. It cannot choose or rename the
  requirement: if the lead has not chosen yet, the helper's writes are refused and it is told to tell its lead.
  A helper can start a solution of its own.
- When you raise a different thing to design, the assistant switches requirement first. The switch is shown in
  the conversation, and the Viewer follows it.
- Every node, run and solution shows which conversation made it.

## Existing workspaces

Nothing is moved and no file is rewritten.

- A requirement recorded by an earlier version reads as before. Its branches read as solutions under their old
  names, `main` and the names of its variants included, and commands that use those names keep working. Every
  node in it counts as a milestone, because it was committed on purpose.
- A requirement that was named after the first message of its conversation can be given a proper name and
  statement at any time. The earlier statement is kept as a dated revision.
- The workspace-wide tree that versions before requirements wrote stays readable in the Viewer as "History".
  In the app it is read-only, and the assistant can adopt it as a new requirement (`derive`). Outside the app, a
  workspace that has only this tree keeps using it until you start a requirement.
- What changes is new work: the first solution of a new requirement is named by whoever starts it, or `s1`, where
  earlier versions created a `main`.

## Working outside the app

In a plain shell or a script there is no conversation, so the workspace itself remembers which requirement and
solution are current.

```bash
os-optics-kit requirement list
os-optics-kit requirement new --name "2x beam expander" --statement "780 nm, 3 mm input, shortest length"
os-optics-kit requirement use d-66dcbdce1ad4
os-optics-kit requirement set --statement "780 nm, 3 mm input, 2x, under 60 mm long"
```

- `list` shows every requirement of the workspace and marks the current one.
- `new` starts a requirement and makes it current. `use` switches to another one. `set` changes the name or the
  statement of the current one.
- The record says who changed the statement: the assistant, unless you add `--by user` for your own words. It keeps
  the newest 20 earlier statements and always the first one. Changes recorded before this have no author.
- You do not have to start a requirement first. In a workspace with no record yet, the first
  `os-optics-kit node commit` starts one, names it after the Project, starts its first solution `s1` and says so in
  its output.
- Runs are recorded by themselves when they go through the Kit: in the OS Optics app, and with
  `os-optics-kit live run`. The run belongs to the current requirement of the workspace that holds the Project
  file, whichever directory the command is started in, and it names its node in one line on stderr
  (`{"node": {...}}`); what it prints on stdout does not change. A plain `os-optics project run` in your own
  shell knows nothing of the tree, and neither does a run in a workspace that has no current requirement; record
  such a result with `os-optics-kit node commit P.json --run RUN`.
- `os-optics-kit node status` prints the state of the current requirement in one document: the statement, each
  solution with its status, newest node, milestones and metrics, and the runs in progress.

Inside the app these choices belong to the conversation, so `new`, `use` and `set` are refused there
(`REQUIREMENT_HOST_OWNED`) and the assistant uses the app's own requirement tool; `list` works everywhere.

## Parallel work

Several assistants, or several conversations, can work on one requirement at the same time.

- **One writer per solution.** Each worker takes its own solution. Two workers never write the same one.
- **A taken name gets a suffix.** When two workers start a solution under the same name, neither is refused: the
  second one gets `name-2`, and the command's output says which name was used.
- **Reading is always possible.** Looking at the state, at a node or at a comparison never blocks a writer.

```bash
os-optics-kit node solution start asphere --from s1 --title "Custom asphere"
os-optics-kit node commit asphere.json --branch asphere --run run-asphere -m "asphere, 12 mm aperture"
os-optics-kit node solution status s1 abandoned --reason "length floor reached"
os-optics-kit node solution status asphere chosen
```

## Checking the record

- `os-optics-kit node verify` checks a node, a solution or a whole requirement: every design file and evidence
  file against its hash, every parent present, every mark pointing at an existing node. It exits 1 when something
  is wrong.
- `os-optics-kit node reproduce REF` runs a node's design again and compares the result with the recorded
  metrics. It answers `REPRODUCED`, `DIFFERENT` (with the recorded and the new value of each metric, and exit
  status 1) or `NOT_COMPARABLE` (with the reason: the node has no metrics, for example, or it was recorded with
  another Engine build).

## Where it is stored

Each requirement has a folder in the workspace, `.os-optics/designs/<id>/`. It holds the requirement's
registration (`design.json`: name, statement, first and earlier statements), its tree, one small record per solution
(`solutions/`) and the marks (`marks.jsonl`). The current requirement of a workspace used outside the app is in
`.os-optics/current.json`. Folder and file names keep the word "design" so that existing workspaces need no
conversion.

The commands are described in the [design tree guide](design-tree.md), the file formats in
[docs/design-tree](../design-tree/README.md), and the Viewer in the [viewer guide](viewer.md).
