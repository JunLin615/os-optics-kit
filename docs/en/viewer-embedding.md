# Embedding the viewer in a workbench

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/viewer-embedding.md)

`os-optics-kit view --embed` serves the [local viewer](viewer.md) for an OS Optics workbench (Web or Desktop) that
shows it in an iframe. This page is the contract between the Kit and the workbench: how the viewer binds and is
found, which pages may frame it, and how the workbench verifies that the framed viewer is the instance it expects
before it reveals the frame or sends it workspace data.

```bash
# as the launcher runs it: the Desktop workbench (dsh-app://app, also the default parent origin)
os-optics-kit view project.json --live --embed --ensure --parent-origin dsh-app://app
# a Web workbench names its exact origin
os-optics-kit view project.json --live --embed --ensure --parent-origin http://127.0.0.1:5173
```

`--embed` never opens a browser (it implies `--no-open`): the workbench frames the viewer.

## Prerequisite: IPv4 loopback

The v1 workbench needs IPv4 loopback (`127.0.0.1`) on Windows, Linux x86_64 and macOS. An embedded viewer binds an
explicit IPv4 socket at `127.0.0.1`, port 0 unless `--port` is given, keeps it open and publishes the port the
operating system assigned as the canonical URL `http://127.0.0.1:<port>/`. It never binds or retries with a host name,
a wildcard address or IPv6. These exit with status 4 and a JSON error on stderr before any descriptor is published:

| Code | Cause |
| --- | --- |
| `EMBED_HOST_INCOMPATIBLE` | `--host` other than `127.0.0.1` (for example `localhost`, `::1`, `0.0.0.0`) |
| `EMBED_BIND_FAILED` | the IPv4 loopback socket cannot be bound (no IPv4 loopback, port taken) |
| `EMBED_ORIGIN_INVALID` | a `--parent-origin` that is not an approved form (below) |
| `EMBED_ENDPOINT_UNPROTECTED` | the descriptor cannot be kept private (below) |
| `EMBED_ENDPOINT_BUSY` | another start holds the descriptor's lock for more than 120 s |

`--parent-origin`, `--endpoint-file` and `--ensure` need `--embed`; `--embed` cannot be combined with `--once`.
Ordinary `view` (without `--embed`) is unchanged: it publishes nothing and keeps its own host and frame rules.

An embedded viewer answers only requests whose `Host` header is its canonical `127.0.0.1:<port>`; any other host
name, including `localhost`, gets `403 FORBIDDEN_HOST`.

Every response asks the browser for a process of its own (`Origin-Agent-Cluster: ?1`). In Chromium a workbench served
from `127.0.0.1` therefore keeps answering clicks and typing while the viewer draws a heavy scene.

## Frame policy

Every response of an embedded viewer omits `X-Frame-Options` and sends
`Content-Security-Policy: ... frame-ancestors 'self' <parent origins>`. The parent origins belong to this viewer
instance and are configured independently of its listener address, with `--parent-origin ORIGIN` (repeatable; it
replaces the default). The default is only `dsh-app://app`, the origin DSH Desktop serves its workbench from. No
`http(s)` parent is ever
implied: a Web workbench passes its own origin explicitly, normally the exact `http://127.0.0.1:<port>` or
`http://localhost:<port>` it is served from, since every page on an approved origin can frame the viewer and, once it
has proved itself, receive its selection messages. Ports are compared in canonical decimal, as a browser serializes
an origin: `http://127.0.0.1:05173` is stored as `http://127.0.0.1:5173`, and a scheme's default port is dropped.

An origin is one of:

- `http://HOST[:PORT|:*]` or `https://...` with a DNS name or an IPv4 literal;
- the exact desktop origin `dsh-app://HOST`: the `dsh-app` scheme and one DNS label as the host, with no port, path,
  user or wildcard. It is lowercased, as browsers serialize it, so `DSH-APP://APP` is stored as `dsh-app://app`. It
  admits that one origin only. For a viewer started with `--parent-origin dsh-app://app`, these are all refused:
  - the update windows' `dsh-app://shell` and any other host (`dsh-app://main`, `dsh-app://appx`,
    `dsh-app://app.evil`);
  - `dsh-app://app:1234`, `dsh-app://app/path`, `dsh-app://user@app` and `dsh-app://*`;
  - `dsh-other://app` and `dsh-app-evil://app`;
  - `http://app`, an opaque `null` and `file://`;
- the scheme source `dsh-app:`, which admits every `dsh-app://<host>`. It is still accepted when given explicitly, for
  launchers that predate the exact form. It is the only scheme-only source accepted: `chrome-extension:`,
  `moz-extension:`, `ws:`, `file:` and every other scheme are refused, since a scheme source admits every page of
  that scheme.

The OS Optics launcher passes the exact `dsh-app://app`. Why the default is the exact origin too: the default serves a
start without `--parent-origin`, and the only workbench that frames an embedded viewer from `dsh-app` is the one DSH
Desktop serves from `dsh-app://app`. Other `dsh-app` hosts (`shell` for update windows) are not the workbench and must
not frame it. A launcher that still passes `dsh-app:` keeps working, because it names the value explicitly.

A `:*` port (for example
`http://127.0.0.1:*`) is accepted when given explicitly but is much broader: it admits **any page served on that
loopback host at any port, including a server run by another operating-system user on the same machine**, which can
then frame the viewer and receive its selection messages once it has proved itself. Prefer the exact port; when a
`:*` origin is used, `view` prints one JSON line `{"warning": {"code": "EMBED_PARENT_ORIGIN_WILDCARD", ...}}` on
stderr. Chromium rejects the source expression `http://[::1]:*` in
`frame-ancestors`, so IPv6-literal parents are refused: **a workbench served from `[::1]` is unsupported in v1**;
serve it from `127.0.0.1` or `localhost`.

**DSH Desktop requirement.** Chromium and Electron serialize the origin of a page on an unregistered custom scheme
as the opaque `"null"`. The viewer treats that origin as unauthenticated, and `frame-ancestors dsh-app://app` does
not match it. DSH Desktop must register `dsh-app` as a standard, secure scheme (in Electron,
`protocol.registerSchemesAsPrivileged([{scheme: "dsh-app", privileges: {standard: true, secure: true}}])`), so its
pages have the origin `dsh-app://<host>`. The automated browser tests cover:

- `http` parents;
- the refusal of an opaque parent;
- the agreement between the bridge's origin rule and the server's.

Whether Electron accepts `frame-ancestors dsh-app://app` must be checked in the Desktop runtime itself.

An ordinary viewer keeps `X-Frame-Options: SAMEORIGIN` and `frame-ancestors 'self'`.

## Endpoint descriptor

Once the listener is bound and the proof routes answer, the viewer publishes its descriptor, by default
`.os-optics/run/viewer.json` in the workspace (`--endpoint-file FILE` names another). With `--tree`, the workspace is
the design-tree workspace the viewer serves (`--tree DIR`, or the one a bare `--tree` finds), so the descriptor always
sits in the tree it names. Without `--tree` it follows `PATH`, not the current directory: the nearest of `PATH`'s
folder (a run directory itself) and its parents that holds `.os-optics/VERSION`, else the folder holding the Project
file or the run directory. The file is compact ASCII JSON
(a path that is not valid UTF-8 is escaped, so it reads back exactly):

| Member | Value |
| --- | --- |
| `schema`, `schema_version` | `"os-optics-kit.viewer-endpoint"`, `1` |
| `url`, `origin`, `host`, `port` | `http://127.0.0.1:<port>/`, `http://127.0.0.1:<port>`, `"127.0.0.1"`, the port |
| `pid` | the viewer process |
| `instance_id` | public random identifier of this start (32 hexadecimal digits), for correlation and cache invalidation |
| `kit_version` | the Kit version |
| `workspace`, `tree_root` | the workspace's absolute path; the design-tree workspace the viewer serves (`--tree`), else `null` |
| `channel` | the live channel (`--live`), else `null` |
| `input` | the resolved input (not secret): `kind` (`project` or `run`), `path`, `project`, `run`, `configuration`, `live`, `evaluate` |
| `embed` | `{"enabled": true, "parent_origins": [...]}` |
| `started_at` | UTC start time, `YYYY-MM-DDTHH:MM:SSZ` |
| `secret` | separate per-instance secret: 32 cryptographically random bytes, unpadded base64url |

Every start draws a new `instance_id` and `secret` together. Publication is atomic (a temporary file in the same
directory, flushed, then renamed over the old one). A clean stop (Ctrl-C, SIGTERM; on Windows also Ctrl-Break)
removes the descriptor if it still names its own instance; a descriptor left by a crash is detected by the health
check below. A start that fails after it has taken the lock (no IPv4 loopback, the input cannot be loaded) removes, still under the lock, a descriptor whose
viewer fails its health check, so a failed start never leaves a stale descriptor behind.

**Protection.** These permissions isolate operating-system users; a process with the same file privileges as the
viewer is inside that boundary.

- POSIX: the descriptor's directory is owned by the user, not a symbolic link and mode `0700`; the default
  `.os-optics/run` is created or tightened so, and any other directory must already be private. Every ancestor up to
  the file-system root, both as written and as resolved through symbolic links, must be owned by the user or root and
  not writable by others unless it is sticky like `/tmp` (as ssh's `StrictModes`), so nothing on the way can be
  replaced. A group-writable ancestor is accepted only when it is sticky or, as in Debian's OpenSSH, its group is its
  owner's private group: the owner's primary group, named after the owner, with no member but the owner and no other
  user's primary group. So
  folders made under the default `umask 002` with user private groups (Debian, Ubuntu) work, while a directory
  writable by a group shared with other users, or by everyone without the sticky bit, is refused; the descriptor's
  own directory must still be `0700`. With directory services that do not enumerate users and group members (SSSD
  or LDAP with enumeration off), the Kit cannot see other users who share the owner's primary group, so a shared
  primary group cannot be detected: on such systems keep the workspace and its ancestors not group-writable
  (`chmod g-w`, or `umask 022`). The descriptor, its temporary file and the lock are then
  created, renamed and removed relative to an open handle of the checked directory, never through a path that could
  be swapped meanwhile; the descriptor and its temporary file are created `0600` and exclusively, whatever the umask.
- Windows: the default directory gets a protected ACL with `icacls`, run by its full path in the Windows system
  directory (never searched for in the current directory or on `PATH`): inherited entries removed, full control for
  the user's SID (read from the process token), inherited by the files created in it. Every descriptor directory,
  default or given with `--endpoint-file`, is then read back and must be owned by the user (or SYSTEM or
  Administrators) with a protected DACL that grants access to no one else (SYSTEM and Administrators, which can read
  any file anyway, aside); a directory that is not is refused, never changed. Every file written or read is checked
  the same way through its handle. A drive that keeps no access control (FAT32 or exFAT, as on most USB drives, and
  many network shares) is refused at once: for a workspace there, give `--endpoint-file` a file in a new folder on an
  NTFS drive (for example under `%LOCALAPPDATA%`), which the Viewer creates and protects as it does the default one.
- When protection cannot be established the viewer exits with `EMBED_ENDPOINT_UNPROTECTED` and publishes nothing.

The run directory holds a `.gitignore` of `*`, so the descriptor and its lock are never committed; case listings and
bundles skip `.os-optics/run/`, and the secret never appears in the startup record, a response, a URL or a log.

## `--ensure`

`--ensure` takes the descriptor's lock, then reuses the viewer the descriptor names only when it is the same
workspace, Kit version, parent origins, live channel, design tree (`tree_root`: a `--tree` start never reuses a
viewer without the tree, nor the reverse) and input (`PATH`, `--project`, `--run`, `--configuration`, `--live`,
`--evaluate`, as resolved), shows what this session may see, and its authenticated health check passes: the CLI sends a fresh nonce to
`http://127.0.0.1:<port>/api/embed/health` (the literal published address; a redirect is a failed check and is never
followed) and verifies the answer's HMAC with the descriptor's secret, which never leaves the CLI. The health answer
is `{v, nonce, instance_id, proof}`: the MAC covers the viewer's origin, its workspace (as the SHA-256 of the path's
file-system bytes) and its process id, which the CLI takes from the descriptor, so the workspace path and pid are
never sent in a response. It then prints the
running viewer's record with `"reused": true` and exits 0. Otherwise it starts a viewer with a new identity, replaces
the descriptor and serves in the foreground (run it detached from a launcher). The startup record's `embed` then holds
`"reused": false` and `"replaced"`: `{"pid", "instance_id"}` of a still-running viewer whose descriptor this start
replaced (it keeps serving, unpublished, until stopped), else `null`. The same holds for a start without `--ensure`. Two `--ensure` starts for one workspace
serialize on the lock, so they share one viewer.

Sessions differ in what they may see only in a workspace with a [team or host-led delivery](delivery.md). There a viewer
is reused by the session that started it. One started outside a host session shows everything, so it also serves the
sessions that no delivery keeps out. The descriptor's `session` holds the SHA-256 of the starting session's id, or `null`.

## Identity bridge

The viewer's own pages (`/`, `/audit`) carry `/assets/embed-bridge.js` in embedded mode. It talks to the parent
window with `postMessage`; every message has `type` and `v: 1`.

| Direction | `type` | Members |
| --- | --- | --- |
| workbench to viewer | `os-optics.auth.challenge` | `nonce` (unpadded base64url, at least 32 random bytes), `instance_id`, optional `downloads` (`["zip"]` when the workbench saves ZIP files), optional `actions` (`["recompute"]` when the workbench runs recomputations) |
| viewer to workbench | `os-optics.auth.proof` | `nonce`, `instance_id`, `proof` |
| viewer to workbench | `os-optics.ready` | `instance_id`, `page`, `capabilities` when there are any, `layout` and `example` (Live page) (after the proof) |
| workbench to viewer | `os-optics.select` | any of `node_id`, `branch`, `case`, `attempt`, `auto: true`, `context`, `session` with optional `lineage` (Live page, `capabilities: ["scope"]`), `design` and `scope` (Live page, `capabilities: ["design-scope"]`), `user_choice: true` (Live page, `capabilities: ["scope-choice"]`) |
| workbench to viewer | `os-optics.context` | `context_id` (`capabilities: ["context"]`); other members are the workbench's and are not read |
| workbench to viewer | `os-optics.insets` | `top`, `right`, `bottom`, `left` in CSS pixels |
| workbench to viewer | `os-optics.theme` | `theme`: `"light"` or `"dark"` |
| workbench to viewer | `os-optics.locale` | `locale`: `"en"` or `"zh-CN"` |
| workbench to viewer | `os-optics.example.show` | optional `case` (Live page, `capabilities: ["examples"]`) |
| workbench to viewer | `os-optics.layout` | `layout`: `"workspace"` or `"presentation"` (Live page, `capabilities: ["layout"]`) |
| viewer to workbench | `os-optics.selection` | `instance_id`, `page`, the current selection and, after `os-optics.context`, its `context_id` |
| viewer to workbench | `os-optics.download` | `instance_id`, `filename`, `mime`, `data` (`capabilities: ["download"]`) |
| viewer to workbench | `os-optics.recompute` | `instance_id`, `request_id`, `attempt`, `case`, `argv`, `command`, `run_dir` (Live page, `capabilities: ["recompute"]`, a workbench with `actions: ["recompute"]`) |
| workbench to viewer | `os-optics.recompute.status` | `request_id`, `state`, optional `reason` and `message` |

**Focus context.** Every page of an embedded viewer lists `"context"` in its `capabilities`. A workbench that shares
one viewer between several conversations may send `os-optics.context` after the proof whenever its focus changes, with
`context_id` (1 to 128 printable ASCII characters without spaces; another value is ignored). From then on every
`os-optics.selection` the page sends carries that `context_id`, and the page sends its current selection again at once,
so the workbench can refuse a selection made for an earlier focus. The id stays across a new challenge by the same
origin (a workbench re-challenges as its proofs age without a focus change); a proof by another origin, or a restart
of the server behind the page, starts without it until the workbench sends `os-optics.context` again. A workbench that never sends `os-optics.context` gets selections without `context_id`, as before.

`proof` is the HMAC-SHA-256, keyed with the decoded secret, of the UTF-8 bytes of the compact JSON array
`["os-optics.viewer-auth.v1", nonce, instance_id, viewer_origin]` (`viewer_origin` is the descriptor's `origin`),
unpadded base64url. The workbench verifies it in constant time, accepts it once, for the nonce it just sent and
before its timeout, and only then reveals the frame and sends workspace context. The Kit's reference verifier is
`os_optics_kit.viewer.embed_auth.verify_descriptor_proof(descriptor, nonce, origin, proof)`.

The viewer page never holds the secret: when its parent sends a challenge, the page asks its own server for the proof
(`/api/embed/proof?nonce=&instance_id=`, only for this instance) and posts it to the parent's exact origin. Injecting
the secret into the page instead would expose it to any local process that can read the page over loopback.

The proof routes refuse a browser request whose `Sec-Fetch-Site` names another site or origin, so another web page
cannot use them. A request without that header (a local process, a non-browser client) is answered, so a local
process can ask the live viewer to sign a nonce of its choosing. That is acceptable under the v1 threat model: the MAC
binds the viewer's own origin and instance id, so what such a process obtains only states that the holder of this
instance's secret serves `http://127.0.0.1:<port>`, which is true and is exactly what a workbench checks; and a
process that later takes over a stale descriptor's port cannot reach the dead instance's secret, so it cannot produce
a proof for the stale descriptor. A process with the user's file privileges can read the descriptor anyway and is
outside the v1 boundary.

The bridge accepts a message only when `event.source` is `window.parent` and `event.origin` matches an approved parent
origin, equals the frame's actual ancestor origin where the browser reports it, and is neither `"null"` (opaque,
unauthenticated in v1) nor the viewer's own origin. Application messages are accepted, and `ready` and `selection`
sent, only after a challenge has been answered, and only with the origin that sent it. A new valid challenge withdraws
the authentication until it is answered; a challenge for another `instance_id` gets no proof, and a viewer restarted
behind an open page drops the authentication: every message the page sends after the proof first re-reads
`/api/embed/config` and goes out only while it still names the authenticated instance, and the page polls it every
second, so an open page never speaks for a new instance on the same port. `select` holds or pins a live case or attempt on the broadcast page and
is passed to the page as the DOM event `os-optics:select`; `insets` set the CSS variables `--os-optics-inset-*`;
`theme` sets `data-os-optics-theme` on the root element. A page part reports its selection with the DOM event
`os-optics:selection-changed`.

**Appearance and language.** In embedded mode the workbench owns the theme and the language: send the resolved
`theme` (never `"system"`; resolve it on the workbench side) and `locale` after `ready`, again whenever the
workbench setting or the system value behind it changes, and after a reconnect. Map any Chinese locale to `"zh-CN"`
and everything else to `"en"`; the viewer ignores any other value. The viewer applies host values without storing
them, hides its own theme and language controls once the first host value arrives (`data-host-prefs="1"` on the root
element), never stores a choice while framed, and follows the system if no host theme arrives within 1.5 s.
Standalone, the viewer keeps its own choices in `localStorage` (`os-optics.viewer.theme`: `system`, `light` or
`dark`; `os-optics.viewer.locale`: `system`, `en` or `zh-CN`), applied before first paint by `/assets/prefs.js`; a
`?lang=en|zh` query wins over the stored language until the user picks one on the page. Both pages have System,
Light and Dark appearances: standalone, the classic page's Appearance control and the Live page's compact control
beside its language button set the same stored choice, so
it holds after a reload and from one page to the other. In a window 900 px wide or less the Live page replaces its
theme control and its language button with a gear button (Settings) that opens a small menu of both (System, Light,
Dark; English, 简体中文), which sets the same stored choices in place; embedded, neither form is shown. Each theme
covers the whole Live page, its 3D stage included. Light draws the stage as ink on paper: a light backdrop and floor,
the bench in grey, and the light in normal blending, each wavelength's colour keeping its hue (near-infrared and
ultraviolet keep their false colours) and darkened only as far as it takes to stand at 3:1 against the paper; the
strands between seats and bench, the tab bar, seats, results, deck, popovers and controls follow. Dark is the
broadcast look: light added on a dark stage, with the bench and every wavelength lifted to the same 3:1. Traced rays
stay stronger than the schematic light drawn before a result. Every ray is drawn on its traced path in both themes;
where beams of several wavelengths travel together (an achromat's F, d and C), each is drawn over the next with a
narrower stroke (the longest wavelength widest), so every colour shows as a rim around the next and all of them end
at their spots: only the stroke's width tells them apart, never a moved path. Both pages switch language and theme in place (the
camera, the bench, the case on air, the selection, a running attempt and open panels stay; the stage changes its
colours without rebuilding its scene). Embedded, both pages stay hidden until the host's first theme arrives (at
most 1.5 s; the workbench's background shows through), so a host set to another theme than the system's does not
flash the other one. The classic (audit) page passes its theme on to the engine's Optical Simulation View in place:
from the first paint, on every change, and when opened through the Live page's `A` key or the design tree's Inspect
↗. The view's toolbar, legend, labels and footer always follow. Its 3D scene follows with an engine that themes its
scene. With os-optics 0.17 and earlier, the scene keeps its dark backdrop in both themes; a later engine release
brings the themed scene without a Kit change. The camera, the selection and the scene stay on a switch, and the
engine's Save PNG never follows the theme. Both pages honour
`prefers-reduced-motion` (the Live camera then starts fixed wide unless `?camera=` says otherwise). The DOM events
`os-optics:theme` and `os-optics:locale` report each applied host value to page parts.

**Bundled example.** The Live page lists `capabilities: ["examples"]` in its `ready`; the audit page omits the member. A
workbench that sees it may send `os-optics.example.show`, with an optional `case` naming a bundled case (without it, the
viewer's default example). The Live page's `ready` names that default as `example`: `{"name", "title", "title_zh"}`, the
entry of `/api/examples` named by its `default` (omitted when the Viewer has no example), so the workbench can describe
the very example it offers instead of promising one of its own. The page reads the list for it (a short read that never
computes an example) before it sends `ready`. The page then shows that case on its stage, read-only and labelled as an
example in the page's language, with its traced light and its target results, in either theme. "Back to your project",
Escape, or a selection of the project's own from the workbench (`select` with `node_id`, `case`, `attempt` or `auto`;
the focus context alone keeps the example) returns to the project. While the example is shown, the project's panels step
aside and its cases keep running underneath. The examples are the Kit's catalog-free cases: those whose `cases.json`
entry has `"catalog": null` and a `project.json`. The viewer server computes one with the Engine on its first request,
in a private temporary directory that it removes at once, and keeps only the scene and a short summary in memory
(`/api/examples`, `/api/examples/<name>`, `/api/examples/<name>/scene`). No model is called, nothing is downloaded, and
nothing is read from or written to the workspace. The message is accepted under the same rules as every application
message: after the proof, and from the authenticated parent. A `case` that is not a case name, or an `instance_id` that
names another instance, is ignored. A name that is not an example shows a notice with the way back.

**Conversation scope.** The Live page also lists `"scope"` in its `capabilities`. After the proof, a workbench names
the conversation in focus with `os-optics.select` `session` (a string of at most 300 characters) and optional
`lineage` (at most 8 such strings: the conversations it was rewound from, newest first), whenever the focus changes and
after a reconnect. The page then shows that conversation's work only: its own cases are those with an attempt that
recorded one of those ids (`live run --session`, by default the workbench's `DSH_OSO_ROOT_SESSION_ID`); while it has
none, the stage is empty under a waiting card; a case of another conversation that the user holds is shown under a
banner that marks it as a reference result (see the viewer guide, "In the workbench", which also describes the
scope control and the requirement the page shows). The `selection` message names the state as `scope`: `"off"` (no conversation named: every
case, as without the capability), `"waiting"`, `"own"` or `"reference"`. A `select` without `session` leaves the scope
as it is, and a `case` or `attempt` in the same message is judged in the named conversation. A workbench that sees no
`"scope"` capability is talking to an earlier Live page that shows every case of the workspace, and should say so.

**Requirement scope.** The Live page also lists `"design-scope"` in its `capabilities`. `os-optics.select` may then
name the conversation's requirement, `design` (its id, `d-...`; `null`: none), and what the page lists, `scope`.
The protocol keeps the earlier names: `design` is the requirement, and the values of `scope` are unchanged.

| `scope` | The page shows |
| --- | --- |
| `"design"` | the requirement `design`: its results, whichever conversation published them, and its design tree. The viewer reads "Current requirement". This is the default when a `design` is named |
| `"conversation"` with a `design` | the same requirement, with the filter "This conversation only" turned on |
| `"conversation"` without a `design` | the conversation's own runs, as described under Conversation scope; the default when no `design` is named |
| `"workspace"` | every requirement of the workspace as one card each, read-only, and the records made without a requirement as "History" (a workspace without requirements: every case, as before) |

A change of `session`, `design` or `scope` resets what the page had scoped. A `select` that names none of the three
leaves the scope as it is. The viewer may choose the other scope, switch the filter, and open a requirement from
the workspace's cards on the page itself; those choices last until the workbench names another conversation,
requirement or scope than it did before. The `selection` message echoes what the page shows as `scope`:
`"workspace"` for the workspace scope, and also while a requirement that the viewer opened from the cards is on
show, since the workbench asked for the workspace; otherwise `"waiting"`, `"own"` or `"reference"` as above. The
filter is the page's own: it is not part of the protocol, and the echoed state does not change with it.

**Scope chosen in the workbench.** The Live page also lists `"scope-choice"` in its `capabilities`. A workbench with
its own scope control (for example a header menu with "Browse all designs" and "Back to this design") adds
`user_choice: true` to the `os-optics.select` it sends when the viewer chooses there, naming the scope as usual
(`session`, `design`, `scope`). The page then drops its own choices (scope, filter, a requirement opened from the
cards) and shows what that message asks for, even when it names the same conversation, requirement and scope as
before. A workbench can therefore follow the echoed `scope` in its own control without its next `select` undoing the
viewer's choice on the page: it sends `user_choice` only for a choice the viewer made in the workbench. Any other value
of `user_choice`, and a `select` that names none of `session`, `design` and `scope`, change nothing.

**Layout.** The Live page also lists `"layout"` in its `capabilities`, and its `ready` names the layout in force
(`layout`). After the proof, a workbench may send `os-optics.layout` with `layout` set to `"workspace"` (the
embedded engineering workspace, shown when the host names no layout) or `"presentation"` (the broadcast look, the
default standalone). The page then sets `data-os-optics-layout` on its root element and dispatches the DOM event
`os-optics:layout` with `{layout}` for its layout code. The choice is the host's: it is never stored. Any other
value, a message before the proof, and the message on a page without the capability (the audit and classic pages)
are ignored.
Inside the workbench the presentation drops its own brand corner (the workbench's header names the product) and reads
whole at the frame's size: tabs as wide as their names (a name wider than a narrow frame's strip takes a second line),
the seats' names and agents, the result's rows and the deck's command rows wrapping instead of being cut, and the
activity lanes naming each case whole, on further lines when one is too short, the traces under the names. In a frame
under 640 px the seats are a narrow rail, each seat's colour and counts with its case's name wrapped under them, and the
deck shows the commands and the activity lanes; under 400 px those two each take the deck's whole width, the deck
scrolling from one to the other. The close-up's caption wraps. The workspace's toolbar wraps its controls to a further
line rather than running past the frame, and its diagnostics drawer is at most two rows of instruments tall (it
scrolls), leaving the stage at least as much.

**Saving files through the workbench.** The workbench frames the viewer without `allow-downloads`, so a download the
page starts itself would save nothing there. Every page of an embedded viewer therefore lists `"download"` in its
`capabilities`, and after the proof it sends a download to the workbench instead of starting it: the 3D view's
**Save PNG** on the audit page, framed directly or in the Live page's Inspect overlay (the overlay's page hands it to
the Live page, which sends it). The message is `os-optics.download` with:

- `filename`: the file's own name made safe: its last path part, every character outside `[A-Za-z0-9._ ()-]`
  replaced by `_`, leading dots and spaces removed, at most 120 characters with the extension kept. Only the
  extensions `.png`, `.csv`, `.json`, `.txt` and `.zip` are sent;
- `mime`: the type for that extension (`image/png`, `text/csv`, `application/json`, `text/plain`,
  `application/zip`). A file whose own
  type is another (other than `application/octet-stream`) is not sent;
- `data`: the file's bytes in standard base64, at most 25 MiB decoded.

A `.zip` (the figure studio's **Export all layers**) is sent only when the workbench listed `"zip"` in `downloads` of its
challenge. Without it the studio sends the PNG files one by one, 1.2 seconds apart, and says so.

The workbench saves the file from its own page (its download or save flow); it accepts the message only from the
authenticated frame at its exact origin, and checks the name, the type and the size again. A file the viewer does not
send (another extension, a larger file, before the proof) is left to the page's own download, which the workbench's
frame may refuse. A file given as a `Blob` is judged by its type and size at once; one given as a `blob:` URL can only
be read after the click, so when it then turns out not to be such a file (or is gone), the page's own download is
started for it then, as if it had not been sent. A standalone page (a browser tab of its own) downloads directly, as
before.

**Recomputing.** The viewer itself starts no run. Where a finished attempt's result is not current (`pending`,
`replaced`, `other-input` or `not-current`), the Live page says why beside the result and shows the `live run` command
that recomputes it as a new attempt in a run directory of its own, for a terminal or the assistant. Its copy button also
works in a frame without the `clipboard-write` permission. The Live page lists `"recompute"` in its `capabilities`.

A workbench that can run the recomputation itself says so in its challenge with `actions: ["recompute"]`. The page then
also offers **Recompute in the app**, and on that press only (never by itself) sends `os-optics.recompute`:

- `request_id`: this request's own id (`[A-Za-z0-9_-]{8,64}`), named again in every answer;
- `attempt` (`"<case>/<n>"`) and `case`: the attempt to recompute and its case;
- `argv`: the arguments of `os-optics-kit`, always beginning `"live", "run"`. The bridge reads them from its own
  server (`/api/live/cases/<case>/attempts/<n>/recompute`), never from the page;
- `command`: the same command as one line, for the workbench's log;
- `run_dir`: the run directory of the new attempt.

The workbench runs `argv` with its own Kit, as an argument list and never through a shell, in the workspace the
viewer serves. It should refuse a request whose `argv` does not begin `"live", "run"` or whose paths leave that
workspace. It answers with `os-optics.recompute.status` naming the same `request_id`, with `state`:

| `state` | Meaning | The page |
| --- | --- | --- |
| `"started"` | the run began | says the app is recomputing and closes the button until the new run ends |
| `"refused"` | the run was not started | says why by `reason`, opens the button again, and keeps the command |
| `"failed"` | the run began and did not finish | says so; the old record stays, the button opens again |
| `"finished"` | the run ended | the new attempt's own result decides what is shown |

`reason` is an optional code (`[A-Z][A-Z0-9_]{0,63}`): `WORKSPACE_READ_ONLY` (the workbench may not write to the
workspace: the page names the restriction and the next step, running the command where the workspace can be written),
`BUSY`, `DECLINED`, `KIT_UNAVAILABLE`, or another code, which the page reads as a plain refusal. `message` (at most 300
characters) is shown as text under it. A status for an id the page did not send, after a final state, or with another
`state` is ignored.

A workbench that asks the viewer to confirm before it runs anything may first answer `state: "confirming"` (not a
final state): the page then says to confirm in the app and keeps the button closed, waiting up to 10 minutes for the
next status instead of saying after 10 seconds that the app did not answer. An earlier page ignores `"confirming"`.

The page keeps its requests across a new challenge and across a passing end of the authentication (a timed-out
config check): once the same origin has answered the next challenge, its statuses for them are taken again. While a
challenge waits for its proof nothing is taken, so a workbench should send a status that falls in that moment after
the proof. The requests are forgotten when the viewer's instance changes or another origin proves itself; the card
then says that the app may still be recomputing. When no answer comes within 10 seconds the page says the app did not
answer and points to the command; when no new run appears within 120 seconds of `"started"`, it says so and opens the
button again. A workbench without the action (an earlier one) and a standalone page keep the command alone.

The new run is a record of its own: the old attempt keeps its record and its missing beam, and never borrows the new
run's light. Its card names the new run once it starts (it ran into the run directory the command gave) and offers
**Show a*N*** to put it on air. **Figure** opens only for the attempt on air whose own result is current and shown, so it
stays closed after another case or project is selected and after a recomputation that failed.

In Desktop, keep the viewer on an origin distinct from the workbench and let the iframe keep its actual origin (for
example `sandbox="allow-scripts allow-same-origin"`), since a sandbox without `allow-same-origin` gives it the opaque
origin. A workbench document that is itself sandboxed (an opaque `"null"` origin) is refused: no proof is ever sent to it. The workbench enforces the published destination through redirects for both its liveness probe and the iframe
navigation.

In embedded mode the Viewer's pages and redirects carry `Cross-Origin-Resource-Policy: cross-origin`, so the
workbench's credential-less `no-cors` liveness probe of the published URL is not refused by the browser; JSON
routes and assets keep `same-origin`, and `frame-ancestors` still decides who may frame the page.

The v1 proof protects a workbench against a stale descriptor whose port another process (without the secret) now
holds. Hostile code with the same file privileges and general relay resistance are outside the v1 threat model.

## Inspect inside the Live page

The workbench frames the viewer without popups, so a link that opens a new tab would open nothing there. Embedded,
the Live page therefore opens the audit page inside itself. This covers the design tree's **Inspect ↗**, the ↗ of
every tree row, the tree detail's attempt links, the version tree's ↗ and ◆ links, and the `A` key. The audit page
(`/audit?node=<id>` or `/audit?stream=<case>/<n>`, from the viewer's own origin) is shown in an overlay over the Live
page, as a same-origin `<iframe>` with `sandbox="allow-scripts allow-same-origin allow-downloads"` (the workbench
frame's own flags plus downloads, so the audit page's 3D view can save its PNG where the surrounding frame allows
downloads; still no popups, top navigation or forms). Inside the workbench, whose frame has no downloads, the 3D view's
**Save PNG** goes to the workbench as `os-optics.download` (see "Saving files through the workbench" above):

- **The Live page is never left.** Its document is not unloaded and the workbench's frame does not reload, so it
  keeps its selection, camera, AUTO, open trees and bundled example. Its event stream and the workbench's
  authentication of the page stay as well: the workbench sees no new `load` and needs no new challenge.
- **Back.** The audit page shows **← Back to Live** (localized; `← 返回实时视图` in Chinese) at the start of its
  top bar, and `Esc` does the same. Both close the overlay by a same-origin call into the Live page, and focus returns
  to the link that opened it. Until the audit page has started (or if it cannot start), the overlay shows its own bar
  with the same Back control, and `Esc` works there too. `Esc` closes the overlay wherever the keyboard is: on the
  Live page, on the audit page, in its 3D view and on an error answer shown in the overlay.
- **Theme and language.** The overlay takes the Live page's theme and language before its first paint (it is a
  framed page, so `prefs.js` makes it host-controlled; the Live page is its host). It follows them in place when the
  workbench changes them.
- **Insets.** The overlay stays inside the workbench's insets (`--os-optics-inset-*`).
- **Nothing outside the page.** No popup, no `allow-popups`, no system browser and no secret in a URL: the overlay's
  URL carries only the node id or attempt key. Only same-origin `/audit` URLs open. Inspect links carry no `target`
  when embedded, and a click of any kind never asks for a new window. Links to other sites (the GitHub and website
  links of the brand corner) are not shown when embedded.
- **The page bridge stays inert inside the overlay.** The overlay's parent is the Live page, not the workbench, so
  the bridge does not run there and the workbench never addresses that frame.
- **The workbench navigates.** A `select` that names a node, an attempt, a case or AUTO closes the overlay; the
  focus context alone (branch, working directory) does not.
- **Examples.** A bundled example shown by the workbench (`os-optics.example.show`) closes the overlay. The example's
  "Back to your project" is unchanged.
- **At the workbench's size.** The audit page is one column in a frame 960 px wide or less: its header, badges and
  figures wrap instead of widening the page, and the 3D view takes the overlay's height left beside the scene's own
  header and footer (at least a 16:9 picture of its width; the page scrolls for the rest). A geometry preview's
  notices read as sentences in the page's language; their codes stay in each notice's tooltip and `data-code`.

A standalone Live page (a browser tab of its own) keeps its new-tab links; there, `A` opens the same overlay. The
audit page opened on its own (a new tab or a direct URL) has no Back control, and its `Esc` still goes to the Live
page (`/`).

The script and its styles are served files (`/assets/live-inspect.js`, `/assets/live-inspect.css`). The page CSP
(`script-src 'self'; style-src 'self'; frame-src 'self'`) has no inline exception.
