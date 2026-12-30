## Share

Heavy packages wait for each other: only one exclusive package runs at a time, while light runs and every `--dry-run` start without waiting. `facet run` waits for the lock it needs; pass `--no-wait` to fail at once with `lock_busy` instead. Light verbs (`list`, `describe`, `skill`, `preview`) never take the lock and work offline from the registry snapshot in use.
