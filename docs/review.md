---
title: Review marks
description: Record a person's correction marks beside an asset and resolve them from an agent.
order: 5
---

# Review marks

A mark is a person's correction on an asset: where it points and what it
says. Marks live in `<asset>.review.json`, a `{"review": 1, "marks": [...]}`
document beside the asset. The file is not part of the asset and not part of
its record: it changes neither the asset's id nor its record, and
`facet check`, `facet prune`, `facet clean` and `facet doctor` ignore it.

Each mark carries an id (`m1`, `m2`, …), the `asset_id` it was made on, the
locator, the `text`, an `author` (`person` unless `--author` says otherwise),
a `status` (`pending`, `observed` or `approved`), and the time it was created.
A mark starts as `pending`; the review flow records what it found with
`review status`, adding a `--note` when the mark is `observed` and stamping
`updated`. Resolving a mark against a corrected asset still closes it as
`resolved`.

List the open marks before correcting an asset:

```console
$ facet review out/voice.wav --open --json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {"asset": "out/voice.wav", "asset_id": "<asset-id>", "marks": [{"id": "m1", "status": "pending", "at": {"t_s": 12.4}, "text": "muellemente sounds bad"}]}}
```

List only the marks still waiting for review:

```console
$ facet review list out/voice.wav --pending --json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {"asset": "out/voice.wav", "asset_id": "<asset-id>", "marks": [{"id": "m1", "status": "pending", "at": {"t_s": 12.4}, "text": "muellemente sounds bad"}]}}
```

Record the correction as a mark:

```console
$ facet review add out/voice.wav --text "muellemente sounds bad" --at 12.4 --json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {"id": "m1", "status": "pending", "at": {"t_s": 12.4}, "text": "muellemente sounds bad"}}
```

Record what the review found on one mark (`observed` needs a `--note`):

```console
$ facet review status out/voice.wav m1 observed --note "muellemente sounds bad" --json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {"id": "m1", "status": "observed", "at": {"t_s": 12.4}, "text": "muellemente sounds bad"}}
```

Close the mark once the corrected asset exists:

```console
$ facet review resolve out/voice.wav m1 --in out/voice-fixed.wav --json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {"id": "m1", "status": "resolved", "at": {"t_s": 12.4}, "text": "muellemente sounds bad"}}
```

## Locators

The locator depends on the asset's kind. Audio and video take `--at SECONDS`
with an optional `--to SECONDS` for a range, counted from the start of the
asset. Images take `--point X,Y` or `--box X,Y,W,H` in the image's own pixels
from the top left. A locator outside the recorded duration or size is refused,
and any other kind is refused naming the supported kinds — both
`invalid_input`.

## Where marks live

The marks file stays on the machine; nothing is sent anywhere. The viewers of
audio, video and image offer a mark control once the registry viewers have it.
