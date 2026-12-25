# node: repair after a power loss

A power loss can leave `VERSION`, a solution's branch file or `HEAD` empty or unreadable. Commands are then refused
with `TREE_OBJECT_CORRUPT`, and the message names this command with the options it needs. Run it once:

```sh
os-optics-kit node verify --repair
```

It writes such a file again only when the records leave one possible content, keeps the damaged one beside it
(`NAME~damaged`), then verifies the whole tree (`tools/node/check.md`). Read `repair` in the answer:

- `restored[]`: the files written again (`path`, `value`, `kept`). Go on working.
- `undecided[]`: the records do not settle it. `message` says why and names one `node ref` command per possible node.
  Compare the nodes (`node show NODE`), run the one that fits, and tell the user which you chose. Do this for every
  branch listed before you repair again. A `HEAD` that cannot be told is moved aside; give `--branch NAME` on the next
  commit.

It never replaces a `VERSION` that states another version (use the kit that wrote the tree), and never changes a node,
an artifact or a recorded event. A damaged node or artifact has no repair: continue from an intact node.
