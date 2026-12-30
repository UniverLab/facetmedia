## Publish

A capability of kind `post` is **outward**: it sends the piece to the lab's
brand account instead of writing a file. It cannot be undone, may cost money,
and the network may keep it as a draft or private. Follow these rules:

- **Dry run first.** `facet run <capability> <piece> --dry-run` sends
  nothing; a paid capability quotes its price instead. Show the person the
  preview or quote (the text, media, account, warnings and cost) first.
- **`--yes` only when the post is meant to go out or money is meant to be spent.** Without it, a real run
  at a terminal asks; with `--json` or no terminal it fails with
  `confirmation_required` (exit 11). Never imply it from another flag.
- **Never twice by accident.** A real run refuses an output folder whose
  receipt already exists with `invalid_input` (exit 2): tell the person both
  ways to send it again on purpose — remove the receipt, or use `--out` for
  another output folder.
- **A repost names its target.** A repost, quote, or reshare carries `target`
  (the post it points at) from the run result onto the receipt and into `verify`.
- **Report the state as it is.** The receipt's `state` is what the network
  really holds. Read it (`published`, `draft`, `private`, `scheduled`,
  `processing`, `unknown`) and report exactly that; never call a draft,
  private or `processing` post published. When a send or read-back answers
  `processing`, `verified_at` stays `null` and `facet check <receipt>`
  settles it later (`data.settled: false` with a `still processing` warning
  for up to 24 hours, then `unknown` on timeout). Name each receipt `warnings` item.
- **Credentials are the person's.** Tell them what to create in the account
  and which `facet secret set <package> <name>` or `facet auth <package>` to run — in their own terminal (`facet auth` alone opens the guided single-choice menu, see **Auth** above). Never ask for a secret in the conversation and
  never pass one to `facet secret set` yourself; check with `facet doctor`.
  Credentials live in an encrypted vault under the facet home (`facet secret
  passphrase` sets or removes a passphrase). The encryption protects against
  reading the vault file, copying it to another machine or user, and backups.
  It does not protect against a program running as the same user on the same
  machine when there is no passphrase, since that program can derive the same
  key.
