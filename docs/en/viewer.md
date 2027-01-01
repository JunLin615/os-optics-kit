# Local live viewer

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/viewer.md)

`os-optics-kit view` opens a lightweight, read-only local web page in your default browser so you can watch an optical
design change in real time while you or a coding agent edit a native Project JSON or write new saved runs.

It runs strictly on loopback (`127.0.0.1`), needs only the core `os-optics-kit` install (`os-optics>=0.19,<0.20`), and
requires **no** `[render]` or `[plot]` extras, **no** Playwright/Chromium download, and **no** cloud account.

## Quick start

```bash
python -m pip install os-optics os-optics-kit

# Watch a saved run directory (3D rays, power ledger, execution status and targets)
os-optics-kit view run

# Watch a native Project file (geometry preview only until a run is attached)
os-optics-kit view project.json

# Watch a Project together with its saved run (tracks freshness automatically)
os-optics-kit view project.json --run run

# Evaluate a Project once into a temporary directory without modifying the input file
os-optics-kit view project.json --evaluate
```

Useful options:

- `--port PORT` / `--host 127.0.0.1` — bind to a specific loopback port (default: OS-assigned free port; non-loopback hosts are refused).
- `--project PROJECT.json` — when opening a run directory, also track freshness against a Project file.
- `--configuration ID` — select one configuration inside a multi-configuration run directory.
- `--poll-interval SECONDS` — file-watch polling interval (default `0.4`).
- `--no-open` — start the server and print its compact JSON ready record without launching a browser.
- `--once` — print one snapshot envelope JSON to stdout and exit.

Press `Ctrl-C` to stop the server cleanly.

## Figure studio

Choose **Figure** on a computed result in either viewer. The drawing keeps the revision that was visible when you opened it, even while a new run arrives. Choose **Apply layout to new result** to pick up the new trace with your edits in place. For an archived node, open its inspection page first.

1. Pick **Paper**, **Article** or **Video**. Paper columns are 90 or 180 mm wide with a 300 or 600 dpi PNG. Article images are 1200 or 2400 pixels wide. Video plates use transparent 1920 × 1080 or 3840 × 2160 frames designed for dark footage. While the studio is open, each preset keeps the size, line weight, color and annotation switches you last set for it. The section, enlarged detail and labels are shared by all three. **Reset** returns the current figure to the defaults of its preset, including the detail and labels. The other presets keep their settings.
2. Choose a section and a wavelength. A path in the XY plane is drawn as seen from above (from +Z). An oblique planar path uses a UV section with its physical basis saved in the layout. Two compatible orthogonal sections share one scale. Show all groups or select three or five evenly spaced records from a fan sorted by angle. Wavelengths that share a path take turns along it, so each color shows. When a long object space takes the width from the lenses, set **Input length** to draw only the last millimeters of the incoming light. The section uses the measured outlines and orthogonally projected ray samples.
3. Enlarge an element or a crossing of the recorded marginal rays. The inset has its own scale bar. Read the calculated metrics for focal length and aberrations.
4. Drag a label to reposition it, double-click to rename it, or use the controls to reset, undo, adjust line weight or switch to monochrome. **Save layout** records the section, component IDs, labels and their positions. **Load layout** matches those IDs on a subsequent result. **Lock frame** retains the physical bounds for a sequence. If a new result extends past those bounds, reframe the shot.

The standalone viewer downloads an SVG with editable text or a PNG. In an embedded viewer the host handles PNG and layout JSON. **SVG source** opens selectable code for copying.

With the **Video** preset, **Export all layers** saves one ZIP with `composite`, `optics`, `rays` and `labels` PNG files from the figure on screen. All share one size and origin. The three layers are transparent, and the composite follows the **Transparent** switch. Empty layers are left out, and the page names them. An app that cannot save a ZIP receives the PNG files one by one. **Preview on** shows a transparent figure over a checkerboard, white or dark background. This affects the preview only, never a saved file.

The in-page studio works without a browser automation package.

### Batch output

```sh
os-optics-kit figure RUN --out first-figure --editor
os-optics-kit figure NEW_RUN --layout first-figure/paper.layout.json --out revision
os-optics-kit figure geometry_2d.json --preset all --layers --out media
```

Command-line rendering uses `os-optics-kit[render]` and local Chromium. Use `--format html` to package an offline editor without rendering. The `--editor` option includes this page beside rendered outputs. The HTML contains optical data. Share just the SVG or PNG when distributing a finished illustration.

Provide a run directory, a viewer scene, an `opensci.optical_section` document, or a JSON wrapper with `sections`. Projects require `--evaluate` to run in a temporary directory. Multiple sources share one browser and produce separate folders. `manifest.json` lists source digests, sizes, files, layers and the parts left out (`omitted`): those without a shape, such as a detector shown only by a marker, and observation planes that no drawn ray reaches. Stack optics, rays and labels in that order. Their frames and scales match. A system without a planar section is refused, and the error gives the `os-optics-kit render` command that draws it in 3D. See the [figure command](../../skills/optical-design/tools/figure.md) for the full option list.

## Live broadcast

`os-optics-kit view PATH --live` turns the page into a broadcast of optical work in progress. At the centre is one
detailed 3D bench, directed automatically. On the left is one seat per design case with the agents (or workers) that
run it, on the right the results, and along the bottom an instrument deck. Each design case gets a browser-style tab,
and each tab opens the case's version history. It is opt-in; nothing else changes.

**Two layouts.** In a browser tab of its own the Live page is this broadcast, the *presentation*. In a frame, the host
chooses the layout. The OS Optics workbench opens the presentation as its Command Center and may switch to the
engineering *workspace*, which is also what a frame shows when its host names no layout:

- one toolbar with the design cases' tabs (each name whole; the tabs wrap to further rows rather than being cut) and
  the camera, hold-view, design-tree, **Diagnostics** and AUTO controls, drawn in the workbench's own type, surfaces
  and rules;
- the design cases (left) and the result (right) as docked columns beside the bench, never over it, each folding to
  a rail; in a narrow frame (a chat docked beside it) the cases start as a rail (their tabs name them) and the result
  becomes a strip under the bench. Where that frame is too short for the whole strip, the result scrolls (wheel, touch,
  or `Tab` to it and the arrow keys) and **More** beside its title points to the rest. The Engine's status stands on
  the target count's own line, so the two are seen together;
- the design tree docked as a column (a strip in a narrow frame) that stays open while you orbit the bench or pick a
  tab, until TREE or `Esc` closes it;
- **Diagnostics** opens session history (04), commands, activity, rate and counts under the bench.
  Close it to return the full height to the stage. Activity strands also follow this control. In a short frame it
  shows one row of instruments and scrolls to the others;
- no brand corner and no link that leaves the workbench; the parts of the frame the workbench's floating chat covers
  are kept clear.

What you fold or open stays for that Viewer page's session. The layout is the host's choice
([embedding](viewer-embedding.md)). The bullets below describe the page itself; the brand corner, the deck and the
strands are the presentation's (in the workspace: the Diagnostics drawer).

```bash
# One command: five lens cases of the kit, worked on at once by three seats
os-optics-kit live demo

# Your own work: open the broadcast, then run Projects of the same folder with a live feed
os-optics-kit view doublet-1.json --live
os-optics-kit live run doublet-1.json --out-dir run-1 --case doublet --case-title "Cemented doublet" --agent A1
```

Until the first run the page shows this `live run` command at the foot of the stage, with `--channel` when the page was
opened on a channel of its own.

### The demo

`live demo` copies five lens cases of the kit's case library into `./os-optics-live-demo`:

- the Sonnar telephoto;
- the MWIR imager;
- the aspheric lens;
- the achromatic objective;
- the three-group zoom.

Each lens is one design case of the broadcast (`sonnar`, `mwir`, `aspheric`, `achromat`, `zoom`). The demo deals the
lenses to seats A1-A3, opens the broadcast and runs them:

- **A1** runs the Sonnar as three branches of one design. The shipped design (d line) is the root version. The F and
  C lines start from it (`--parent`), and each line is edited once more on its own branch.
- **A2 and A3** run the other lenses: the MWIR imager refocused once, the aspheric lens once (about 3 minutes), a
  focus sweep of the achromatic objective that goes back to an earlier version once (a branch), and the zoom from 35
  to 105 mm with one position run twice (a retry).

Every run writes a new Project file, an `edit` of an earlier one, and is an ordinary `live run --case`. The tab of a
lens stays the same across all its file names.

On an idle machine the show takes about 6 minutes; it takes longer on a busy one. With the default
`--max-heavy 4`, at most four long runs go at once, each needing about 1.2 GB and one CPU core.

| To | Use |
| --- | --- |
| Lighten the load | `--max-heavy 2` |
| Show only the Sonnar | `--lenses 1` |
| Lengthen the show | `--rounds 3` |
| Choose the lenses | `--case NAME`, repeated |
| Broadcast variants of your own lens | `--project P.json` |

`live demo` prints one JSON line when the page is ready (`READY`, with its URL, design cases and seats) and one when
the runs have ended (`RUNS_ENDED`, the runs of each case with their versions and attempts). The page keeps showing
the results after the last run until `Ctrl-C` (exit status 130); with `--exit-when-done` the demo stops it once the
runs have ended (exit status 0). Refused input exits with status 4. The same command again starts over.

### `live run` and the channel

`live run` is `os-optics project run --progress json` with its progress records copied to a live channel, a folder
outside the run directory:

- **Channel location:** a Project in a workspace (the nearest folder from the Project's folder up that holds a
  workspace's records: `.os-optics/current.json`, `.os-optics/VERSION` or `.os-optics/designs/`; the
  [design tree](design-tree.md) and the OS Optics Agent's workspace have them) uses the
  workspace's channel `.os-optics/live`, shared by every Project of the workspace and by its Viewer. A run that may
  write only inside its workspace, such as a command an agent runs in its sandboxed shell, can publish there, and the
  running Viewer shows it without a restart. The folder is created private to you (mode 0700 on macOS and Linux;
  on Windows it has the workspace's access). Keep it out of version control (`.os-optics/live/` in `.gitignore`).
  A Project outside a workspace keeps one channel per Project folder under your own cache folder:
  `%LOCALAPPDATA%\os-optics-kit\live` on Windows, `~/.cache/os-optics-kit/live` elsewhere. A folder keeps that
  cache channel after a workspace is created around it (for example `view P.json --live`, `live run`, then the first
  `node commit`), so the running Viewer still shows the later runs and each case's versions go on in one place;
  `live case list --project P.json` prints the channel a Project uses. The
  `OS_OPTICS_KIT_LIVE_CHANNEL` environment variable replaces that default for `live run`, `live case` and
  `view --live`; `--channel DIR` overrides both.
- **Channels of earlier kits:** kits before this one used the cache folder for every Project. What they published
  there stays there: `live case list --project P.json` names it in `earlier_channel` when it exists, and
  `view P.json --live --channel DIR` or `live case list --channel DIR` reads it.
- **A workspace that was moved or imported:** its Live history keeps its results. A recorded run is looked for at the
  same place in the workspace as it lies now, and the same check as ever decides whether it is that attempt's: a run
  directory that another run has used since shows as replaced. The older folder is only read. A run
  committed there (`node commit --run`) links its attempt to the node as before the move. A copy must keep the files'
  modification times, as the import of OS Optics does.
- **Behaviour:** its output, run directory and exit code are those of `os-optics project run`, and a signal stops it
  as it stops that command. A channel that cannot be written never fails the run: a warning goes to stderr and the
  run continues without a broadcast.
- **Input:** `live run` reads the Project once and registers those bytes as the version. The Engine gets a private
  copy of the same bytes in the Project's own folder (`.NAME.live-*.json` for `NAME.json`),
  removed when the run ends (a copy left by a killed `live run` is removed by a later run beside it). So the run computes exactly the registered version, even when the file is edited
  meanwhile, and pattern files still resolve from the Project's folder. Where the Engine's output names the copy,
  `live run` prints the path you gave instead. When the copy cannot be written (a read-only folder, for example),
  the Engine reads the file itself and a `LIVE_INPUT_UNPINNED` warning goes to stderr: an edit before the Engine
  starts is then detected after the run. When the Project the Engine computed (`RUN/project.json`) is not the
  registered version, `live run` warns `LIVE_INPUT_CHANGED` with the version and both digests, keeps the Engine's
  exit status, and the attempt has no result for its version (`other-input`).
- **Run directory:** one live run at a time per run directory. A `live run` into a run directory that another live
  run is still writing is refused with exit status 4 before anything is written (`RUN_DIR_BUSY`); give it another
  `--out-dir`. On Linux and macOS this also holds while an Engine runs on after its `live run` was killed; on
  Windows the Engine ends with its `live run`, however that ends.
  Running into the same directory again later is fine: the later run replaces the earlier one, whose
  result becomes `replaced`.
- **Design case:** `--case ID` names the design the run works on: one tab and one seat on the page. Keep the same
  `--case` for every revision of a design, whatever the Project file is called. Give each new design its own
  `--case`; reuse a case only to continue that design. `--case-title` is its display name (the default is the
  Project's name, on the first run).
- **Conversation:** `--session ID` names the conversation that publishes the run. The default is the
  `OS_OPTICS_KIT_LIVE_SESSION` environment variable, else the OS Optics workbench's `DSH_OSO_ROOT_SESSION_ID` (the
  conversation a team helper works for), else its `DSH_SESSION_ID`; with none of them, the run names no conversation.
  It is recorded on the attempt and on a new version (`session`), on a new case (`created_session`), and in `live
  case`, and the workbench uses it to show each conversation its own work (see "In the workbench" below). An id is 1
  to 128 characters of letters, digits, `.`, `_`, `:` and `-`, starting with a letter or digit: `--session` with
  another value is refused (`SESSION_INVALID`, exit status 4); an environment value that is not one is ignored with
  the warning `LIVE_SESSION_IGNORED`. A run whose parent is the case's current version from another conversation
  (no `--parent` or edit record named it) warns `CURRENT_FROM_OTHER_SESSION` with that conversation: name the parent,
  or use a new `--case` for a new design.
- **Seat:** `--agent NAME` names who started the run. The default is the `OS_OPTICS_KIT_LIVE_AGENT` environment
  variable, which an orchestrator can set once per worker.
- **Note:** `--label` is a short note on this run's version, shown in the version history.
- **Names:** `--agent`, `--case-title` and `--label` take 1 to 48 printable characters; another value is refused.
  Default names are shortened to fit. Case and version ids are 1 to 64 characters of `a-z`, `0-9`, `.`, `_` and `-`,
  starting with a letter or digit. A version id may not end in `.project` (the name of a version's Project copy);
  one that does is refused (`VERSION_ID_INVALID`).

`--stream-id` and `--project-name` of earlier kits still work as `--case` and `--case-title`.

The broadcast reads the channel, so a closed or slow page never slows a run, and a run without `live` is unchanged. A
result is shown only when its run directory still holds the run that attempt wrote, computed from its version's
Project content.

### Versions of a design case

A design case is a tree of versions:

- **Version:** one Project content of the case, `v1`, `v2`, ... in order of registration (or the id given with
  `--version`). A run whose Project content equals a version of the case is another attempt of that version (a
  retry), whatever the file is called. A version is never changed afterwards.
- **Parent:** the version it was derived from, or none for a root. A run declares it with `--parent VERSION` (an id,
  or `vN`), `--parent-project FILE` (the version holding that file's content) or `--root`. A run that declares
  nothing gets the version holding the content its edit record (`NAME.changes.json` beside the Project, written by
  `edit`) started from. Without an edit record, or with one that changed nothing, it gets the case's current
  version, else no parent. File names, titles and times never decide a parent.
- **Attempt:** one `live run`, numbered 1, 2, ... across the case. Several attempts of one version are retries; an
  attempt that has not ended when a later attempt of the same version starts is shown as superseded.
- **Current version:** the version the agent works from. Each run makes its version current, unless
  `--keep-current`; `live case current` sets it. Looking at history on the page never changes it.

When a run cannot be registered as asked, `live run` refuses with exit status 4 before the Engine starts, with a JSON
error on stderr: `PARENT_NOT_FOUND` (no such version, or no version holds that Project content), `VERSION_CONFLICT`
(`--version` names a version with other content), `PARENT_IS_SELF`, `BASE_NOT_REGISTERED` (below) or `RUN_DIR_BUSY`.
A retry of an existing version that declares another parent than the version records runs as an attempt of that
version, with a `PARENT_MISMATCH` warning: versions are never changed.

An edit may start from content that is not a version of the case yet, for example an edit of a file that was never
run with `live run`:

- **The base file still holds it:** when the file the edit started from (the record's `base.file`) still holds that
  content, `live run` first registers it as a version of its own, marked `"registered_as": "base"`. Such a version
  has no attempt and no label, and it does not become current. Its parent follows the same rule from its own edit
  record, up to 16 levels back: a version of the case, or another base registered the same way. A base without an
  edit record is a root. When its record's base is neither a version of the case nor available, the base has no
  parent and `parent_basis` `unknown`: its ancestry is not known. The run's version then has the base as its parent
  (`edit-record`). A `BASE_REGISTERED` warning names the versions registered this way.
- **The base file has changed, but another case of the requirement holds the content:** for example an edit of a
  version of another solution's case, whose file was rewritten after the edit. `live run` registers a copy of that
  version as the base, with no parent in this case, `parent_basis` `other-case` and `copied_from` naming the case
  and version it copies. The run's version has it as its parent (`edit-record`), and the `BASE_REGISTERED` warning
  names the copy.
- **The base file is gone or holds other content, and no case holds it:** `live run` refuses with exit status 4
  before anything is written (`BASE_NOT_REGISTERED`, with the case, the base's digest and file, and the case's
  versions). Declare the parent with `--parent VERSION` or `--parent-project FILE`, or start a new root with
  `--root`. An ordinary run that a host feeds or publishes by itself is not refused: its version has no parent and
  `parent_basis` `unknown`.

After registration, `live run` writes one line to stderr, so an agent can read which version and attempt it got:

```json
{"live":{"case":"doublet","version":"v2","number":2,"parent":"v1","parent_basis":"edit-record","attempt":3,"created":false,"registered_bases":[],"channel":"CHANNEL","session":null}}
```

`parent_basis` says how the parent was found (`root`, `explicit`, `edit-record`, `current`, `unknown` or, for a
base copied from another case, `other-case`); `created`
is false for a retry; `registered_bases` lists the base versions registered for this run, oldest first; `channel` is
the channel folder; `session` is the conversation recorded (`null`: none). Stdout stays the Engine's.

A run that belongs to a requirement also names it on that line: `design` (the requirement's id), `solution` (the
solution the run belongs to, once the requirement has one) and, when a host bound the process to a working copy,
`variant`. Outside a host the requirement is the current one of the workspace that holds the Project file. When
such a run finishes with a result it becomes a node of its solution, and one more line on stderr, after the run's
own output, names the node:

```json
{"node": {"node_id": "5a1e...", "label": "s1·4", "solution": "s1", "requirement": "d-66dcbdce1ad4", "created": true}}
```

Stdout is the same with and without a requirement. A run that could not be recorded warns `NODE_NOT_RECORDED`
on stderr and keeps its exit status ([finished runs become nodes](design-tree.md#finished-runs-become-nodes)).

Serial revisions with new file names, one design case:

```bash
os-optics-kit live run doublet-1.json --out-dir run-1 --case doublet --case-title "Cemented doublet"
os-optics-kit edit doublet-1.json --edits thinner.json --out doublet-2.json
os-optics-kit live run doublet-2.json --out-dir run-2 --case doublet
```

`doublet-2.json` becomes `v2` with parent `v1` (its edit record names `v1`). Running the same file again is a retry,
attempt 3 of `v2`:

```bash
os-optics-kit live run doublet-2.json --out-dir run-2b --case doublet
```

A branch from an earlier version:

```bash
os-optics-kit edit doublet-1.json --edits wider-stop.json --out doublet-3.json
os-optics-kit live run doublet-3.json --out-dir run-3 --case doublet --parent v1 --label "wider stop"
```

Five design cases in parallel by one agent, on one channel:

```bash
export OS_OPTICS_KIT_LIVE_CHANNEL="$PWD/live" OS_OPTICS_KIT_LIVE_AGENT=A1
os-optics-kit view sonnar.json --live &
os-optics-kit live run sonnar.json --out-dir runs/sonnar-1 --case sonnar &
os-optics-kit live run mwir.json --out-dir runs/mwir-1 --case mwir &
os-optics-kit live run asphere.json --out-dir runs/asphere-1 --case asphere &
os-optics-kit live run achromat.json --out-dir runs/achromat-1 --case achromat &
os-optics-kit live run zoom.json --out-dir runs/zoom-1 --case zoom &
wait
```

Branches of one case may run at once as well; give each its `--parent`, since the current version moves with every
run.

### Reading the history: `live case`

```bash
os-optics-kit live case list --project doublet-1.json
os-optics-kit live case show doublet --project doublet-1.json
os-optics-kit live case current doublet v1 --project doublet-1.json
os-optics-kit live case style doublet bench --project doublet-1.json
```

Each prints one JSON document. The channel is `--channel DIR`, else the one `live run` uses for the Project given
with `--project P.json`, else `OS_OPTICS_KIT_LIVE_CHANNEL`.

- `list`: every design case of the channel with its title, current version, counts of versions, attempts and running
  attempts, its agents, its latest attempt and `archived` (true when the case has had no activity for 12 hours).
- `show CASE`: the case's versions with their parents, children, edit records and attempts, and a `tree` of text
  lines. Each attempt has its status (`running`, `finished`, `failed`, `cancelled` or `lost`), `superseded`, its run
  directory and `result`: `recorded` (the run directory still holds that attempt's run), `replaced` (it now holds
  another run), `other-input` (it holds a run of other Project content than the attempt's version) or `none`.
- `current CASE VERSION`: makes that version current and prints the previous one.
- `style CASE [auto|optical|bench]`: reads or sets how the page draws the design (below).

Unknown cases and versions are refused with exit status 4 (`CASE_NOT_FOUND`, `VERSION_NOT_FOUND`).

### Optics alone or on a bench: `live case style`

The page draws a design in one of two styles.

- `optical` shows the lenses, stops, light, image and observation planes, and the equipment the Project models. The
  camera frames these and the light that reaches the first element.
- `bench` adds a laboratory setting: a table, a rail or posts, holders and source housings. These are drawn for context.
  No Project declares them, and they are not part of the design.

A design starts with the setting `auto`, which picks the style from what the design says of itself: its title and
requirement, a declared `design_intent`, a beam splitter, mirrors that fold the path, modelled detectors and dumps, or a
lens prescription with an image plane. An interferometer opens on a bench. A lens opens as optics alone, however many
field sources it has, and so does a design that gives no clear sign.

Ask your assistant for the other style, or set it yourself:

```bash
os-optics-kit live case style expander bench --project expander.json
os-optics-kit live case style expander.json bench
os-optics-kit live case style expander --project expander.json
os-optics-kit live case style expander auto --project expander.json
```

The design is named by its case, its Project file (also before its first run) or a run directory. The command prints
the `setting`, the `style` drawn and `why`; without a style it only reads. An open page follows within a second, keeps a
view you hold, and stays on the same run and version.

Each design keeps its own setting, also after the viewer restarts. It is stored in the channel, apart from the design's
records: the Project, its hash, its runs and the design tree do not change, and nothing is computed again. An unknown
design is refused with `CASE_NOT_FOUND`, an unknown style with `SCENE_STYLE_INVALID` (exit status 4).

### Older channels and runs that declare no case

- A channel written by an earlier kit (its `streams/` folder) is shown read-only: each old stream is a case
  `~ID` with its attempts and no versions, and its results stay verifiable. Nothing writes `streams/` any more. An
  earlier viewer does not show runs of this kit: update the viewer too.
- A `live run` without `--case` joins the one case whose versions its edit record names. Otherwise its case id is
  derived from the Project's name and path, one tab per Project file as before. A run of a requirement's solution
  keeps one case per solution. A case belongs to the solution whose run created it (a case written without one: the
  solution of its oldest attempt that names one). A run joins only a case of its own solution or of none. When
  another solution created the file's case, its runs of the file get a case of their own (the first solution keeps
  the file's case, even after another solution ran in it with `--case`), so each solution's tab shows its own
  versions. Agents should pass `--case`.
- `?stream=ID` (an audit link of an earlier kit) opens the design case `ID` when there is one, else the earlier
  kit's stream `~ID`; `?stream=CASE/N` names attempt N.

### On the page

- **Tabs:** one per design case, in the order the cases first appeared. A tab never moves or disappears while the
  page is open. It shows the case's status, title, the agent of its newest attempt (all agents in its tooltip) and
  what it does now (`v3 · trace 41%`, `2 runs in progress`) or its latest result (`v3 4/5`, `v3 failed`). Left and
  Right move between tabs; Enter or Space selects one.
- **Earlier cases:** a design case with no activity in the 12 hours before the viewer started is archived (`live case
  list` shows it with `"archived": true`). It has no tab and no seat, and AUTO never puts it on air, but it stays
  browseable: **Earlier N**, at the end of the tab row when there are N archived cases, lists them with their title,
  agent, last activity and current version. Enter or a click on one opens its version tree; picking a version or
  attempt there holds it as history, as in any other case, and AUTO returns to the live cases. A new attempt of an
  archived case moves it back to a tab.
- **Version history:** the small button after each tab opens the case's version tree: one row per version, children
  under their parents, with badges for the current version, running attempts, what is on air, the latest result,
  the agent and the version's note or edit. Under each version are its attempts (`a1 ✕`, `a2 4/5`, `a3 ⟳`, `lost`,
  `superseded`), each with a link to its audit page. An attempt whose run directory holds a run of other Project
  content has no result: it is dimmed and marked `other input`, like `replaced` and `not current`. Up and Down move
  between rows, Right and Left open and close a row or enter its attempts, Enter or Space picks, Esc closes.
- **Holding and history:** click a tab to keep that design case on screen (the camera keeps moving). Pick a version
  or attempt in the tree to inspect it: the page holds that attempt, marked `v2 · a1 · history`, and new activity
  never moves it. **AUTO** returns the choice to the director. Inspecting history never changes the case's current
  version. Drag to look around; the director resumes after a pause, or press **HOLD VIEW** to keep your angle.
- **Running, late or lost:** while `live run` lives it writes a heartbeat every 5 seconds, so a long run stays
  running however rarely the Engine reports progress. A heartbeat older than 20 seconds marks the run late (still
  running). A run whose `live run` process is gone, or whose heartbeat is older than 60 seconds, is lost and is never
  put on air.
- **Shots:** the director returns to a wide operations shot (seats, bench, results) and moves in for close-ups:
  - the glass while the Engine computes;
  - the element an edit changed;
  - the light reaching the image plane when a result lands. A tab plays this once per result. When the page is built
    again in that tab (you return from the workbench's chat, or reload), the bench is there at once with its light.
- **Scene style.** A design is drawn as optics alone or on a laboratory bench (`live case style`, above).
- **Light on the bench.** A straight lens train may show a faint guide while the run is in progress.
  A folded bench waits for the trace. Light then follows the verified ray segments, turning at each reflection
  and continuing along each branch from its split point. The animation follows geometric path length.
  The detector marks light up as each beam arrives. Surfaces and light keep their contrast across the bench.
- **Observation planes.** A virtual observation used solely by secondary rays stays out of the main-path view.
  Where a folded preview cannot distinguish several unassigned virtual observations, Live waits for the trace
  before placing them. Named measurement targets and catalogued devices remain visible. A non-absorbing
  measurement followed by another screen on the same path appears as a transparent grid. In the bench style, mounts
  and holders provide visual context. The project, analysis and ray records are unchanged.
- **Choosing a receiver.** In **Results → Observation plane**, choose an observation ID. The page follows a
  unique target plane or a sole observation automatically. Multiple targets or multiple observations without
  a target open in **Overview**. There is no implied image plane in that view. A Live link can request an
  initial ID with `?observation_id=out` or `&observation_id=out` after other query parameters. A single
  observation without sampled-light data shows these controls only when requested by ID. Manual choices
  stay with that case in the page while the ID exists. **Hide other planes** changes the drawing alone.
  **Face plane** looks from +N toward the plane's design origin. **View back** looks from −N.
  Both views keep local +V up when available. Release **Hold view** to resume.
  Select a deferred plane to see its reference outline even without a result.
- **Reading a receiver.** The score covers the run's declared targets. When every target is power, the
  neutral count says how many power targets were met. Image quality and stray light need separate evidence.
  The selected receiver shows its power when known. For sampled light, the counts refer to crossings on
  that plane across the recorded spectrum. Several wavelengths, branches or passes can share one emission
  sample. Never add through-plane readings to infer total energy.
  Expand the preview count for the plane origin, axes and any preview centre. The latter is the arithmetic
  mean of the selected display markers projected onto that plane, a camera cue only. With no markers the cue
  returns to the design origin. A preview can miss light recorded by the monitor. **Preview paths** can
  isolate the displayed paths reaching that plane or one such path and its incident branches. These controls
  read the existing scene without tracing or changing reported measurements.
  Select a finite plane by ID to plot up to 128 counted crossings as pink dots. Use the checkbox to
  hide them or turn them on for an automatically selected plane. Live takes actual positions at even
  intervals in saved record order across all sampled lines of that verified run. Positions can overlap.
  The dots carry no power scale and can appear without a preview path. Path filters affect only the
  preview. The control requires a saved crossing table for that plane.
- **Mirror sides and coatings.** In the layout or a verified run, choose a component, its member or array
  cell if present, then a surface or facet group. Only entries with `traced: REFLECTED` are listed. On a
  `SURFACE_SET`, front and back follow the positive and negative normal. A `FACET_SOLID` has inside and outside
  faces. **Default** marks an omitted side, front for a surface and inside for a facet group. A double-sided
  mirror uses the same coating on both sides unless the back or outside has its own coating.
  The panel shows the coating’s incidence range and reference, wavelength bands and declared power fractions
  R (reflectance) and T (transmittance), with separate s and p values when supplied. A mirror can have R = 0.
  For a spectrum or angle table, the panel gives the range and dependence only. With no matching Project the
  scene can show only its explicit side and coating facts. Inspection leaves the run and its readings unchanged.
- **Focus and reflections.** The visible beam follows the sampled pupil rays, including a waist between
  two optical surfaces. Where those samples stop, the chief ray continues on its own. At a mirror or prism
  the two strokes join on the projected footprint. Screen brightness is a display setting. Use the results
  panel for quantitative readings.
- **Work in progress.** In presentation mode, a coloured trail links the active seat, design tab and result
  along the top and sides of the stage. It clears when the activity ends. In the workspace these cues appear
  only with **Diagnostics** open.
- **Brand corner (presentation):** the upper left shows OS Optics with links to opensci-optics.com and GitHub; they
  open in a new tab, so the broadcast keeps running (embedded, the corner keeps the name only, and the workspace has
  none). In a close-up it fades to one line at the left end of the tab row, OS Optics ·
  opensci-optics.com (still a link); the tabs stay in place. The wide shot brings back the panel and its GitHub link.
- **Deck (presentation; the workspace's Diagnostics drawer):** the recent commands, an activity lane per seat (Engine progress over the last two minutes, with its
  commands and results marked), the interaction rate in events per second with its last five minutes, and the run
  counts. An event is one interaction seen live: a dispatched run or edit, an Engine progress record, or a run's end
  (its result, a failure or a stop). Commands keep their own list, marks and total (`Σ … cmd`). Where the page follows
  one conversation or requirement, a command row or lane of other work says whose it is, as its tab does (`Not linked to
  a conversation`, `From another conversation`, `earlier conversation`). In the workbench the deck is as tall as its
  instruments need, up to about a fifth of the frame.
- **Time since the last call:** when nothing runs and nothing was reported for 3 seconds, the activity panel shows a
  quiet pulse with the time since the last call, `last call 12 s ago`, and the seat of that call says `last call`. After
  3 minutes without a call the pulse rests. The page cannot tell whether the agent is thinking or has finished, so it
  states only the time.
- **History (04).** The strip covers the entire session, scaled to fit (the newest
  stretch of activity without a pause of an hour, up to 12 hours): every seat's events as one area, each finished
  run as a marker coloured by its targets met, the nodes runs became, milestones and deliveries, each solution's
  first run and the requirement's start, the best share of targets met so far (else a script's best merit) as a
  step line, the gaps between calls faintly shaded, `now` at the right edge and the span as a label
  (`0 – 42 min`). Hover names what is under the pointer; a click on a run or a node marker selects that attempt.
  The hub rebuilds the strip from the channel after a Viewer restart. In presentation it sits above the
  command, activity and rate panels and collapses to a line in a close-up. In the workspace, open
  **Diagnostics** to see it. Very small frames can omit the strip.
- **Results:** a result shows its targets and its spot diagrams, the run's own pupil rays on the image plane. The
  results of its parent versions stay beside it, and every other case shows its newest result. A run whose Project
  declares no targets reads **Computation finished · no acceptance target set** (`done` in the rows, tabs and
  version tree), in neither the met nor the unmet colour. While a later attempt runs, or after it failed, the
  card says **Earlier run finished** instead. What the Engine says of the model stands on a line of its own
  under the target count: **Outside the model's scope**, with the light paths still shown, or **Engine status:
  undetermined**. Elsewhere (tabs, seats, rows, the version tree, the deck) such a count has a dotted line under it and
  is never in the met colour; its tooltip gives the Engine's words. In a short window the presentation's result
  scrolls in its column.
- **A missing beam:** a finished attempt without a current result says why beside its result, and **Figure** stays
  closed with the same reason. `pending`: the result is still being checked. `replaced`: another run has taken its run
  directory, or the directory is gone. `other input`: that directory holds a run of other Project content. `not
  current`: the run failed the current check, with the reason (the Engine or catalog has changed, the run files are
  damaged, the Project cannot be read, ...). **Copy command** gives the `live run` command that recomputes the recorded
  Project as a new attempt in a run directory of its own; run it in a terminal or give it to your assistant. The old
  record stays. Should the Project file change before you run it, the command is refused (`VERSION_CONFLICT`); the page
  then gives one that uses the channel's copy. The page itself starts nothing; in a workbench that runs recomputations
  (see [embedding](viewer-embedding.md), "Recomputing") **Recompute in the app** asks it to, and the card says whether
  it started, was refused (for example, the app may not write to the workspace) or failed. Once the new run starts,
  the old card names it and **Show a*N*** puts it on air; **Figure** opens for the new run only when its own result is
  current. Without the command it says what to do instead: open the newer run of the same version, correct the
  Project, or run the design again from your own file.
- **Fixed wide camera:** `D` or **DIRECT** switches the camera between directed shots and a fixed wide view. Fixed
  wide never moves on its own: results light the bench in place and still fly to the results. It reframes only when
  the bench or the window changes. It is independent of holding a run; `?camera=wide` opens the page with it. The
  choice is kept for the browser tab, including a trip to the audit page.
  On a folded path, an escaping sample can cross an observation plane far outside its finite aperture.
  Automatic framing keeps the optical system in view even if that crossing falls off screen. Choose fixed
  wide explicitly to include the distant endpoint. The path and the recorded crossing counts stay intact.
- **Hold this view:** turn, pan or zoom to the framing you want, then press `H` or **HOLD VIEW** (a pin in a narrow
  window). The camera stays there, still open to your own orbit, pan and zoom, until you press it again. Light,
  results and panels go on, and newer versions of the same design appear under the same view. AUTO stays on that
  design meanwhile. Releasing eases the camera back to the directed shots or the fixed wide view, whichever
  **DIRECT** says. Going to another design releases it too, since its bench needs its own framing. The hold is off
  when the page opens.
- **Keys:** `A` opens the audit page of the attempt on air (the page described above, at `/audit?stream=CASE/N`, for
  example `/audit?stream=doublet/3`) inside the Live page, over the broadcast, with a **← Back to Live** control;
  that control or `Esc` returns to the broadcast exactly as it was (the camera, the case or attempt held, AUTO and
  any open tree stay; the page never reloads). `D` toggles the fixed wide camera. `H` holds or releases the view.
  `F` toggles full screen.

### Any agent's work: scripts, runs and lookups

Once a Live channel exists for the work, what any agent does with the Engine shows on the page, with no setting and
no OS Optics host: the Kit registers a monitor provider with the Engine (entry point `os_optics.monitor_providers`,
`os_optics_kit.live.provider`), which the Engine asks for every evaluation and command that has no monitor of its
own. The channel exists once `view --live` has been opened in the workspace (it creates `.os-optics/live`), or a
product sets `OS_OPTICS_KIT_LIVE_AUTO`; without one nothing is written. In a plain folder (no workspace around it),
`view --live PROJECT` opens the folder's own channel in your user cache; from then on the scripts, runs and lookups
in that folder and the folders directly in it are fed to it.

- **A script's evaluations** (`os_optics.local.EvaluationSession` in `python opt_asphere.py`): one attempt per
  process, labelled with the script (`python opt_asphere.py`), in a case of its own per script. Its lane shows the
  evaluations as they happen (thinned to 8 records a second), and its row counts them with the best so far
  (`120 evaluations · best 3/4`). An evaluation whose Project declares targets that nobody assessed (the script
  asked for no requirements) is no "0/4": it counts, but it is never the best and draws no step on the history
  strip; while no evaluation has assessed them, the row shows the count alone and its tooltip says the targets were
  not assessed. The attempt ends when the process exits, with its exit code; when the last evaluation failed and the
  process still exits with 0, the attempt shows failed (4). On Python 3.11 a call to `sys.exit` looked up
  after the first evaluation starts watching for `SystemExit` in the outermost frame. If the script catches it
  and later raises a new `SystemExit`, the new code counts. An existing trace (such as a debugger), a `sys.exit`
  looked up before the first evaluation (as in console scripts), or a `raise SystemExit` alone can leave the
  exit code unknown (`exit_code` null, `exit_code_known` false, shown as finished). An attempt whose last
  evaluation failed stays failed (exit code 4,
  `exit_code_known` false, `failed 4 (exit code unknown)` in the tree of `live case show`). A script that ends
  normally, also after a `SystemExit` it caught, ends with 0. Under `python -i` (also `PYTHONINSPECT` with a
  terminal for input, which opens the prompt after the script in the same way) or in a REPL the exit code is the one
  the session ends with: that of a `SystemExit` at the prompt, else 0 at a plain end of input, or 130 where the
  statement before the end of input was ended by a `KeyboardInterrupt` (Ctrl-C, a typed `raise KeyboardInterrupt`),
  since Python then dies by SIGINT; any later statement undoes that, and the REPL of Python 3.13 exits 0 there. From
  Python 3.14, whose patch releases differ in how such a session ends, the exit code of an interactive session after a
  `KeyboardInterrupt` that Python shows itself (one that ends a statement at the prompt or the script of `python
  -i`, or Ctrl-C at the prompt), or after a `sys.exit` at the prompt of the REPL that follows a script, is unknown,
  never a wrong number.
  Before Python 3.12 the watch must see the exit in the same statement as the `sys.exit` call.
  Otherwise the code is unknown, including at a plain end of input. The session continues after an exception
  at an interactive prompt, a `sys.exit` caught there, or one that leaves the script of `python -i` (including
  from a file the script runs). In a notebook, a REPL or a Viewer started with `--evaluate` it ends after a minute without an evaluation, and
  the next evaluation opens a new attempt. The `multiprocessing` workers of a script share its one attempt; when `Pool`
  kills its workers and the script evaluates nothing itself, the attempt shows as lost. It registers no version and
  never becomes a node: scripts are exploration. AUTO never puts it on the stage (it names no Project).
- **`os-optics project run`** outside the workbench gets the feed `live run` gives: the run registered with its
  bytes, its progress on its seat, its result verified, and a run of a requirement a node of its solution.
- **Lookups** (`os-optics catalog …`, `schema`, `--help`, `results …`, `project check`, the Kit's own commands that
  run nothing on the Engine) become one line each of the channel's `commands.jsonl`: the commands panel lists them
  (`CMD`, with how long they took), the rate and the `Σ cmd` total count them, the history strip draws them. A
  file of 1 MiB becomes `commands.1.jsonl` and replaces the one before it, so the two hold the newest few thousand.
- The Kit's analyses (`sweep`, `sensitivity`, `tolerance`, `optimize`, `field-points`) are fed where such a channel
  exists too, not only under `OS_OPTICS_KIT_LIVE_AUTO`.

An Engine without the provider hook keeps today's behaviour: runs through `live run` and the workbench, analyses,
nothing more. The feed never changes a number, a hash or a run file, and a failure in it never stops the work.

### In the workbench: the current requirement

Embedded in the OS Optics workbench, the Live page shows the requirement of the conversation in focus
([how work is organised](requirements-and-solutions.md) explains requirement, solution, node and milestone). The
workbench names the conversation and its requirement after its proof. What belongs to a requirement is what its
runs recorded when they were made, never a guess from times, paths or names.

- **Scope:** a control in the page's top bar chooses what is listed: **Current requirement** (the default) or
  **Whole workspace**. Cases of the workspace's other requirements are put away, and the control's title counts
  them.
- **This conversation only** is a button beside the scope control: a filter on what is listed, not a scope of its
  own. It narrows the tabs, the seats, the lanes, the command rows, the tree and what AUTO puts on the stage to
  what the conversation in focus did. When that leaves nothing, a card says that the conversation has not run
  anything for this requirement yet. Where no conversation is open the button is disabled and says why. A
  conversation that has no requirement is shown with the filter on.
- **Whole workspace:** one card per requirement, with its name, the start of its statement, up to four of its
  solutions with their status, milestone and node counts and runs in progress, and when it was last worked on;
  then, when the workspace has one, a **History** card for what was recorded without a requirement (the
  workspace-wide tree of an earlier kit). Opening a card shows that requirement,
  with **← All requirements** leading back. This view is read-only.
- **Solutions:** the tabs, the seats and the activity lanes are per solution. A solution's tab shows its title or
  name, how many files it holds and whether it is chosen or abandoned; its version history lists its files. A file
  two solutions run is a case of each (above), so it is on both tabs, each with its own versions. Runs that name no
  solution, such as those an earlier version recorded, keep the grouping by design case described above. An
  analysis that `OS_OPTICS_KIT_LIVE_AUTO` feeds (`sweep`, `sensitivity`, `tolerance`, `optimize`, `field-points`)
  shows as running on its Project's case; a study specification names that Project with `project` or
  `base_project` (`--base` overrides it).
- **Waiting:** while the requirement has published nothing, the stage is empty under the card "Waiting for this
  requirement's first visualization". Nothing of another requirement is put on air, the Viewer's own Project is
  not shown as this requirement's, and the deck's **targets met** reads `—`. The first run replaces the card as
  it starts.
- **Reference results:** a result of another requirement or of another conversation that you open is shown under
  a persistent banner, "Reference result, not this requirement" (or "not this conversation's"): it is not
  evidence for the current requirement. A control on the banner leads back.
- **Conversations as labels:** every run, node and solution names the conversation that made it. A conversation
  that continues another's work adds to the same solutions; the earlier conversation's versions stay in the version
  tree, marked as an earlier conversation's.
- **Archived cases** of the requirement get their tab back, so work resumed a day later finds its result.
- **Returning** to another conversation shows its requirement as it was. Holds and pins are not carried from one
  conversation to another.

Standalone (`view --live` in a browser), and in a workbench that names no conversation, the page shows every case of
the channel as described above.

`OS_OPTICS_KIT_LIVE_LOST_S` (seconds, at least 5) shortens the time after which `view --live` calls a silent run
lost; it exists for tests.

### Tuning Live appearance

The viewer loads [live-appearance.json](../../tools/os_optics_kit/viewer/assets/live-appearance.json) once
per page load. In a source checkout, edit a number and reload Live to try it. The two themes have independent
settings. A value of 1 represents the neutral level. The table's distance fade defaults to 0. A missing or
invalid profile leaves the built-in rendering in place.

| Display setting | Keys |
| --- | --- |
| Chief ray strength and width, sampled pupil rays | `axis`, `axisWidth`, `pupil` |
| Beam fill, edge and focus emphasis | `body`, `rim`, `focus` |
| Glow, reflection accents, motion and colour saturation | `halo`, `contact`, `pulse`, `saturation` |
| Table fade, hole contrast and contact shadows | `tableFade`, `tableContrast`, `shadow` |
| Glass highlights, mirror highlights and reflected light on the table | `glass`, `mirror`, `bounce` |

The dashboard reads [live-instruments.json](../../tools/os_optics_kit/viewer/assets/live-instruments.json)
separately. Adjusting one theme's charts or task animations leaves the camera and stage materials in place.

| Display setting | Keys |
| --- | --- |
| Activity and rate grid strength | `grid` |
| Activity trace width and fill | `curveWidth`, `curveFill` |
| Rate bar opacity | `bars` |
| History trace width and fill | `historyWidth`, `historyFill` |
| Task flow intensity | `flow` |

The display profiles leave the project, focus position, ray paths, chart data and event timing unchanged.
Use `python scripts/check_repo.py` to validate the files, then run
`python -m pytest tests/test_live_path_reveal_browser.py tests/test_live_instruments_browser.py` to check
both themes in Chrome with the Engine and Playwright installed. Plot and stage colours are the `--cv-*` and
`--gl-*` custom properties in `live.css`.

## The design tree (`--tree`)

`os-optics-kit view ... --tree [DIR]` (with or without `--live`) adds the [design tree](design-tree.md) of the
workspace `DIR` to both pages. Without `DIR`: inside a host the bound workspace; else the nearest folder from the
viewed file's folder upward whose `.os-optics/` holds `current.json`, `VERSION` or `designs/`, else the nearest
from the current directory upward, else the current directory itself. The tree the viewer opens is the current
requirement's (`current.json`) once it has a node, else the workspace-wide tree of an earlier kit, else the newest
requirement's that has a node; a workspace with requirement trees only is served like any other. A
running viewer follows the current requirement: when a new requirement gets its first node, or `requirement use`
chooses another one that has a node, the page changes to that requirement's tree within about two seconds, without a
restart or a reload. Until that first node the page keeps the tree it shows (in an older workspace, the
workspace-wide tree, named History). A folder with no tree at all is
refused (`TREE_NOT_FOUND`, exit 4) with the step that makes the first node ("run its Project ('os-optics-kit live
run <project.json>') or commit it ('os-optics-kit node commit <project.json>'), then start the viewer again"),
and `--tree` does not combine with `--once`. The ready record names the workspace and its `tree_seq`. A viewer started without `--tree` answers `/audit?node=…` and `/api/tree/…` with `404`
(`TREE_NOT_ENABLED`) and draws no ◆ node links.

```bash
os-optics-kit view designs/lens.json --live --tree          # the command center with its design tree
```

- **In the command center** the TREE button opens the tree, summary first. The requirement is at the root, with
  its name, its statement and its state. Under it are its solutions, each with its title or name, its status, its
  node and milestone counts, when it was last worked on and its newest metrics. Under a solution are its
  milestones; the other nodes are folded into one line, "N nodes", which opens in place. The chosen solution and
  the path to it are highlighted, abandoned solutions are dimmed and folded, a solution that started from a node
  of another solution hangs under that solution, and runs in progress show on their solution. A node is labelled
  with its solution and its position in it (`b2·3`: the third node of `b2`) and its commit message; the node id is
  in the detail view. A tree an earlier kit wrote shows its branches as solutions and every node as a milestone.
  Clicking a node (or Enter) selects it; the selection is kept for the tab. The panel under the tree says how the
  node would be shown and links the linked live attempts; **Inspect ↗** (and the ↗ of every row, and the ◆ beside
  an attempt that names a node in the version tree) opens `/audit?node=<id>`, for a node of a requirement's tree
  `/audit?node=<id>@<requirement>`. A click on the ◆ also selects that node in the tree; a node the tree does not
  show opens nothing there. The command center's 3D stage does
  not yet draw the selected tree node; **Inspect ↗** opens the node itself in `/audit?node=<id>`. In a browser
  tab of its own these links open a new tab; embedded in the OS Optics workbench (which opens no windows) they
  open the audit page inside the Live page, with **← Back to Live** and `Esc` leading back to the tree as it was
  ([embedding](viewer-embedding.md#inspect-inside-the-live-page)).
- **`/audit?node=<id>`** is the classic page for that node: its scene, rays, ledger and targets, pinned to the node.
- **Read only.** Selecting a node, old or new, never writes the store and never moves a branch or `HEAD`; a preview
  is built in a private temporary folder. Every endpoint is GET/HEAD only.
- **A big tree opens at once.** A tree whose journal names more than 400 nodes is shown before every node file is
  read: the summaries come from the commit events first (their node summaries say `"pending": true`, with no
  metrics or artifact roles yet), a background reader checks every node file, newest first, and the tree's state
  counts what is left in `pending_nodes`. When it is done the page reads the complete summaries once (the stream's
  resync reason `checked`). A node you open is always read and checked in full. `node verify` remains the check of
  every Project and artifact.
- **A closed panel reads nothing.** While the tree panel is closed it fetches no scope document when the tree
  changes; it reads the scope once when it is opened again.
- **Script API.** `window.OSOpticsTree` on the Live page: `select(id, store)` opens the panel on that node and
  returns `true`, or returns `false` and opens nothing for a node the panel does not show (another requirement's,
  outside the scope); `state()` reports, among others, `opened` (the panel is open) and `stale` (the tree changed
  while the panel was closed).

A node is shown from the first of three sources that holds, and the envelope says which (`tree.render.source`, with
the sources tried and why they did not hold in `tree.render.tried`):

1. **`run`** — the run of a live attempt linked to the node (its attempt or end record names `node_id`), when the
   attempt has ended, the viewer binds the run to it (`run_binding` own), the run's manifest is the one the node
   archived (`run.manifest`, when it did), and the run's Project is the node's (Engine hash and file digest). The
   result is a computed run that is current. Refusals: `NO_LINKED_RUN`, `RUN_MISSING`, `RUN_UNREADABLE`,
   `RUN_REPLACED`, `RUN_PROJECT_MISMATCH`, `RUN_NOT_BOUND`, `RUN_NOT_CURRENT`. A run directory that changes later is
   noticed within a second and the node is resolved again.
2. **`archived`** — the node's archived viewer evidence: artifacts with the roles `viewer_scene_json` (the scene
   document) and `viewer_snapshot_json` (a snapshot or a `/api/snapshot` envelope); either may be gzip-compressed
   (a `.gz` file). Each is read up to 64 MiB, its size and SHA-256 checked against the node, decompressed up to
   128 MiB, and used only if the snapshot states the node's Project hash and the scene's content hash. Its snapshot id
   is `tree-<node16>-<sha12>`. Refusals: `NO_ARCHIVED_VIEW`, `ARTIFACT_MISSING`, `ARTIFACT_TOO_LARGE`,
   `ARTIFACT_CORRUPT`, `ARCHIVE_INVALID`, `ARCHIVE_PROJECT_MISMATCH`, `ARCHIVE_SCENE_MISMATCH`.
3. **`preview`** — the node's Project (object verified by its hash, relative resources beside it), as a geometry
   preview, labelled `TREE_GEOMETRY_PREVIEW` and never a computed result.

| Endpoint | |
|---|---|
| `GET /api/tree/state` | `tree_seq`, `head`, `refs`, branches with their node counts, `node_count`, `rotated_segments`, `problems`; `requirement` and the solutions members (below) |
| `GET /api/tree/scope?scope=S&design=ID&session=C&lineage=C&probe=1` | the trees a scope shows, as `groups` (below); `probe=1` leaves the node summaries out |
| `GET /api/tree/refs` | `refs` and `head` |
| `GET /api/tree/nodes?after_seq=N&branch=B&limit=L&offset=O` | reachable nodes (of `B`) committed after seq `N`, oldest first, at most `L` (default 200, at most 1000); with `N` 0, nodes no commit event names (a ref moved to them) come first, parents first, from the `O`-th on; `more`, `next_after_seq`, `next_offset` continue the pages |
| `GET /api/tree/node/<id>` | the node, its summary, `render`, `run_status` (linked attempts) and links |
| `GET /api/tree/node/<id>/snapshot` | the node's envelope (also `/api/snapshot?node=<id>`) |
| `GET /api/tree/node/<id>/scene?snapshot_id=S` | the pinned scene document (`409` once superseded) |
| `GET /api/tree/node/<id>/events` | the node's event stream (also `/api/events?node=<id>`) |
| `GET /api/tree/artifact/<sha256>` | an artifact (or resource) a stored node names, size- and hash-checked |

A node summary (in `nodes`, and of `/api/tree/node/<id>`) holds `node_id`, `parents`, `message`, `t`,
`project_hash`, `refs`, `branches`, `seq`, `commit_branch`, `changes`, `metrics`, `artifact_roles`,
`archived_view`, `conversations`, `links` and what the tree's solutions and marks say of the node:

| Member | |
|---|---|
| `solution` | the solution the node belongs to (the branch of its first commit), or null |
| `ordinal`, `label` | its 1-based position on that solution, and `<solution>·<ordinal>` (`b2·3`) |
| `milestone` | whether it is a milestone: marked, or committed on purpose and not unmarked |
| `marks` | the marks set on it: `milestone`, `delivery` |
| `auto` | true when only the kit's own commits for finished runs and studies recorded it |
| `note` | the words of the newest mark it carries that has words (a milestone's or delivery's `-m`), else null; the panel shows a milestone by them |
| `pending` | true while a big tree's node file has not been read yet: the summary comes from its commit event (above) |

`/api/tree/state` also gives `pending_nodes`, the node files a big tree has still to read (0 when all are
checked). `/api/tree/state` and every group of `/api/tree/scope` describe the requirement and its solutions:

| Member | |
|---|---|
| `requirement` | `{"id", "name", "statement"}`; null for the workspace-wide tree |
| `solutions` | the list `node status` prints (name, title, status, reason, `from`, `head`, `nodes`, `milestone_count`, `milestones`, `last`, `metrics`, `conversations`), each with `running`: its runs in progress (`attempt_key`, `label`, `session`, `started_at`, `activity`, `liveness`; at most 50) |
| `chosen`, `unassigned`, `counts` | as in `node status` |
| `solutions_truncated` | true when the tree has more solutions than the list holds |
| `running` | runs in progress that no listed solution takes |

`/api/tree/scope` answers `{"scope", "design", "sessions", "fingerprint", "groups"}`. `scope` is `design` (one
requirement, named by `design`), `workspace` (every requirement, then the workspace-wide tree when the workspace
has one) or `conversation`
(the nodes the conversation `session`, with its `lineage`, committed). Each group is one tree: `store`, `design`,
`title`, `historical` (the workspace-wide tree), `exists`, `listed`, `tree_seq`, `refs`, `head`, `node_count`,
`truncated`, the members above and, without `probe=1`, `nodes`: every node summary of a tree of up to 2000 nodes,
else its newest 2000 (`truncated` true). `fingerprint` changes whenever what the scope shows may have changed: a
commit, a mark, a solution record, the requirement's registration, a run that starts or ends. The other
endpoints take `store=ID` (a requirement's tree; `store=~` the workspace-wide tree) and the same scope
parameters; a node or tree outside the scope is `404` (`NOT_IN_SCOPE`). The refusals use the words of
requirements and solutions: `STORE_NOT_FOUND` "not a requirement id", `TREE_NOT_FOUND` "requirement ID has no
node yet" and, for `store=~` in a workspace with requirement trees only, "this workspace has no workspace-wide
tree (History); its requirements' trees are store=<requirement id>", `BRANCH_NOT_FOUND` "no solution 'B'
(branch)", `SCOPE_INVALID` "design= is not a requirement id" and "scope=design names its requirement: add
design=<requirement id>".

Unknown nodes and branches are `404` (`NODE_NOT_FOUND`, `BRANCH_NOT_FOUND`), a bad query `400`. A stored node
whose fields cannot be used as the design-tree contract states them (a hash that is not 64 hex digits, an artifact
extension outside `[a-z0-9]{1,16}`, an artifact role outside the store's rule `[a-z][a-z0-9_.-]{0,63}`, a field of
the wrong type) is `422` (`TREE_OBJECT_CORRUPT`) and left out of
`nodes`; no path is ever built from such a value. Store files that are not regular files are never read
(`ARTIFACT_UNREADABLE`).

**Live updates.** The page's own stream (`/api/events`) carries `tree` events next to `state` and `live`. The first
is `{"kind": "hello", "store", "tree_seq"}` (`store`: the requirement whose tree it is, `~` for the workspace-wide
tree). Each new stretch of the journal is `{"kind": "events", "from_seq", "tree_seq",
"events", "refs", "head"}`: a client that holds `from_seq` applies it and reads the new nodes with
`/api/tree/nodes?after_seq=from_seq`. `{"kind": "resync", "reason", "tree_seq"}` and any `from_seq` other than the
one it holds tell the client to read `/api/tree/state` and every page of the nodes again; so does every reconnect.
The reasons: `rotation` (the journal rotated a segment), `gap` (the seqs read are not exactly `from_seq + 1` to
`tree_seq`; events of types this viewer does not know still count), `refs` (a ref or `HEAD` move made nodes
reachable again that no commit in the stretch added, which `after_seq` paging would miss), each sent right after
that stretch's `events`; and, alone, `reset` (the journal went back, as when a workspace is restored),
`unreadable` (the journal could not be read), `tree` (the viewer now shows the tree of the current requirement
instead of the one before; `tree_seq` is the new tree's) and `checked` (a big tree's background reader has read every node
file, so the summaries are complete). `/api/live/state` holds the tree's state under `tree`, and an attempt there names its
node (`node_id`) when its records do. A case, a version and an attempt there also name their `solution` (null when
the run names none; a record of an earlier kit that names a `variant` reads as that solution), and a case lists
the `solutions` its attempts name, newest first. With `--tree`, `/api/live/state` also lists the workspace's
requirements under `designs`: `id`, `name`, `statement` (and `title`, `spec` as the registration holds them).

## What the page shows

- **Interactive 3D optical path & traced rays** — reuses the engine's local 3D viewer directly (offline, zero CDN), distinguishes traced branches, drawable rays and recorded plane-crossing rows (working cleanly on `--ray-data summary` runs and runs without observation planes), and pairs the view with branch color chips showing power and termination.
- **Honest unevaluated geometry** — Project-only views resolve catalog and nominal dimensions through the engine's layout API without running ray tracing; parts lacking resolved dimensions are explicitly tagged as schematic placeholders.
- **Power ledger** — total input power, power residual, conservation check, stacked channel proportion bar, exact channel values/units (`W`, `mW`, `µW`) and per-element breakdown.
- **Engine codes in words** — notices, power channels, path endings and target issues read as words in the page's language, each with its exact code (`BULK_LOSS_UNKNOWN`, `UNTRACED_REFLECTION`) beside it for a report.
- **Execution, integrity & freshness** — separates execution completion (`COMPLETED` vs `PARTIAL` with exhausted budgets), model scope, manifest hash integrity and freshness (`CURRENT` vs `HISTORICAL`).
- **Target assessments & observation planes** — displays `MET`, `UNMET`, `INDETERMINATE` and `NOT_APPLICABLE` assessments alongside measured values, declared bounds and bounded/untraced power intervals on partial runs.
- **Bilingual UI (`EN` / `中文`)** — switch display language directly in the top bar without restarting.

## Live-follow and safety guarantees

- **Read-only by design**: the viewer never edits your Project JSON or run directory, and refuses mutating HTTP methods (`POST`/`PUT`/`DELETE`/`PATCH` return `405`).
- **One atomic snapshot**: geometry, traced rays, power ledger, execution status and targets are bound to the same `snapshot_id` both on disk and in the browser (via `/engine-view/<snapshot_id>/` and atomic scene-panel swap). The server never returns bytes from snapshot B for a request targeting A (`409 SNAPSHOT_SUPERSEDED` if evicted), and the viewer never publishes a run that fails manifest integrity verification. The engine's viewer code under `/engine-assets/` is the same for every snapshot and is served independently of the snapshot cache; a scene that was evicted, or a frame that failed to start, is abandoned and the page moves on to the newest valid snapshot without a refresh, keeping the previous verified frame meanwhile.
- **One frame for plane coordinates**: `quantities[].plane` reports `origin_mm`, `u_axis`, `v_axis` and `normal` in the design frame after the selected configuration, where the 3D scene draws the plane, in Project-only, matching-run and historical views alike. A plane attached to a device keeps `pose_frame: DEVICE_LOCAL` and `device_id`; the pose as the Project writes it is in `declared_pose`.
- **Geometry preview is never a computed result**: opening a Project without a run shows nominal component/plane geometry only, with no rays and an explicit uncomputed state. `--evaluate` runs once into a temporary directory and never auto-reruns on subsequent edits.
- **No stale misattribution**: when an attached Project changes relative to its run, freshness flips to `HISTORICAL`, old numbers and rays are withheld, and the updated geometry is shown until a matching run is written.
- **Graceful recovery from partial writes**: if an agent is mid-write (truncated JSON or half-copied run), the viewer enters a waiting state while holding the last valid snapshot, then updates automatically as soon as valid files settle.
- **The camera stays where you put it**: a new revision (a Project edit, a new run, traced rays giving way to geometry only and back) is drawn through the camera you were looking through, whether you moved it or left the first framing. The view buttons, Fit and Reset reframe on request. A geometry-only view of a historical run starts on that run's view directions.

## What an agent can read

The page states what it shows twice, and both agree with `GET /api/snapshot` (the `snapshot` of its envelope):

- **Attributes of `#app`** for the snapshot on screen: `data-revision`, `data-snapshot-id`, `data-status` (`ok`, `waiting`, `error`), `data-result-mode` (`computed_run`, `stale_run`, `geometry_preview`), `data-computed`, `data-freshness` (`CURRENT`, `HISTORICAL`, `UNDETERMINED`, `RUN_ONLY`, or empty when not checked), `data-project-hash`, `data-execution-outcome`, `data-requirement-outcome`, `data-power-available`, `data-power-conserved` (`true`, `false`, or empty when the ledger is withheld), `data-branch-count`, `data-geometry-only` and `data-drawable-ray-count`. Each is the value of the same field of the snapshot, empty where that field is null. `data-requirement-outcome` is `execution.requirement_outcome`, or `target_summary.requirement_outcome` when the snapshot has no execution (a stale run or a geometry preview).
- **The visible text**: a badge that does not apply is hidden **and empty** (`aria-hidden="true"`), so the page's text never holds the verdict of an earlier snapshot. On a stale run, for example, there is no "Power conserved" anywhere in the DOM.

The active 3D frame (`iframe.engine-frame.active`) carries the same `data-snapshot-id`, and `data-camera` says whether it took over the previous frame's camera (`carried`) or starts on the engine's framing (`default`).

## Checking a release in a browser

`python scripts/released_viewer_check.py OUT_DIR --engine-version 0.14.0 --kit-version 0.5.0` (in a checkout of this repository) installs the published wheels into a fresh environment outside the checkout, checks their SHA-256 against PyPI, and follows a saved run, a Project edit and a re-run in one page of a local Chrome, comparing the page, `/api/snapshot` and the engine's `results` commands at each step, and requires that the page carries its camera from one revision to the next. `OUT_DIR` receives a JSON record of every check (`released-viewer-check.json`), a screenshot per revision, the engine outputs and the viewer's log; `--kit-source .` checks a build of the checkout instead. The default Project (the `detector-measurements` case) needs no catalog service; `--input example:KIND` uses catalog products and needs it. No workflow runs it: run it by hand after a release, on each operating system to check (for example Linux and Windows).

The script never removes or overwrites anything it did not write. `OUT_DIR` and `--work-dir` must not be, contain or lie inside the checkout (or `--kit-source`), and neither may be the other or inside it; paths are compared after resolving `..`, links, junctions and, on Windows, letter case, and a directory that does not exist yet is compared through its deepest existing ancestor, so another spelling of the same place (a `\\?\` prefix, an administrative share) is recognised too. `OUT_DIR` must be new or empty, or a directory the script wrote before: it lists every file and directory it writes there in `released-viewer-check-files.json`, and a later run into that directory removes exactly those entries. A directory holding anything else, and a `--work-dir` that exists and is not empty, are refused with exit status 4 before anything is removed or written. A record that cannot be written, for example because that list was damaged during the check, also gives exit status 4 (`SETUP_ERROR`). Without `--work-dir` the environments go to a new temporary directory, removed at the end unless `--keep-work`.

## Relation to other commands

- Use `os-optics-kit view` for **live local inspection** in your ordinary browser.
- Use `os-optics-kit view --embed` to show the viewer inside an OS Optics workbench iframe: see
  [Embedding the viewer in a workbench](viewer-embedding.md).
- Use `os-optics view RUN --no-browser --snapshot DIR --views iso` for browser-free static system views.
- Use `os-optics-kit render` or `os-optics-kit present` for presentation-grade figures, galleries and slide bundles.
