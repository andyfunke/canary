# Canary · Atlas symbolic observer

Canary is an independent, offline module for placing symbolic watches on bounded graph alternatives. The host owns the board, permissions, alias resolution, history and Execute transaction. Canary owns the decision. The earlier execution observer remains in Git history at 7a5ff87. This package is incompatible with the old Python interface.

## Play the four-path example

Run Node 18 or newer in this checkout.

```sh
node cli.js solve distinguish @four --drops 1
node cli.js solve distinguish @four --drops 2
node cli.js prove sameInput @four --all
node canary.test.js
```

In Atlas, type `atlas.canary` and press Tab, then Enter. The command previews two observations on the four candidate paths. Execute accepts the observation layer once. Cancel discards it. Clipboard serializes symbolic evidence. In the inspector choose a station, then use Canary, or type `atlas.canary solve distinguish @board --drops 2` with a node selected. Compare takes the directed routes touching the selected endpoints. Use @board for declared one-hop alternatives. With both Compare endpoints selected, use `atlas.canary solve distinguish @paths --drops 2` to follow directed walks up to six hops, including repeated visits. Use `atlas.canary inspect @paths` to list them. Each traversal stops at the first selected receiver. A hop address such as @hop2:R045 refers to the second visit position on a path. It makes no assertion of actual traversal.

## Terminal

The CLI takes the words following `atlas.canary`. It uses the example by default. Supply `--snapshot file.json` before the command to provide a resolved snapshot. The CLI plans in memory and prints JSON. Application requires the board session.

| Command | Effect |
|---|---|
| help | Show command syntax |
| inspect, trace, compare or capture followed by @board or @four | Return the current bounded path table |
| solve distinguish @board --drops 2 | Maximize the distinct pairs separated by new watches |
| solve collide @board --drops 2 | Locate a nearest pair of distinct producers with the same exact input |
| mark @R001, unmark @R001, protect @R001 | Preview a directed placement, removal or protection |
| mark @mid:R001 | Watch the middle of a directed route |
| prove sameInput @board --all | Evaluate the common-input claim over the eligible domain |
| explain @p1, commit @p1, cancel @p1 | Address the current in-memory Atlas proposal |

Use the selected scope's exact target IDs. Inspect the bindings before making a commitment. A mark belongs to one scope. Marks on a different board or source do not silently transfer.

## API and evidence

Require canary.js or embed its reviewed bytes as AtlasCanary. Use four() or fromRoutes(snapshotId, routes) for a starting scope. A route supplies id, from, to, source, target and optional guard. A caller may supply explicit bounded alternatives with refs, unknown, input, producer and hops. Each target declares id, op and surface. Derived targets can name an origin. The host supplies resolved graph membership and trusted bridge declarations. The engine checks the declared scope and ancestry. It cannot establish that an upstream mapping is truthful.

run(snapshot, text) compiles a single command. planCanary(snapshot, request) accepts the resolved solve format in request.schema.json. The role canary.player.v1 only uses the permitted intersection of tools. session().dispatch(snapshot, text) retains a single preview. Apply it with the same session's applyCanary(proposalId, currentSnapshot). The session consumes the proposal on the first attempt. cancel() discards it. Host history handles undo.

The search checks authority and protected references, then maximizes the union of separated rival pairs. It minimizes new drops for equal coverage and prefers original targets before mirrored ones and stable ID order. Existing watches are free. Unknown values never separate a pair. Search is synchronous and bounded at 64 candidates, 384 targets, 8 additional drops, 6 hops and 10,000 subset evaluations. Partial searches cannot commit. No independent confirmation, upstream write, runtime canary firing or engine permission is implied by a symbolic mark.

The reference puzzle spans A and B through join1. It has paths 00, 01, 10 and 11. The A watch produces 0011 and the B watch 0101. Either alone resolves four of six pairs. Together they separate all six. The mirror shares its parent's observation.
