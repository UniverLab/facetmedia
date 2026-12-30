## Fix

When `verify` fails, run `facet preview --json`: it names the field that broke and the viewer that shows it. Fix the piece, run again, then `facet check <asset>` to re-judge. `facet check` never makes anything; it only re-verifies.
