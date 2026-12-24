---
name: paidecho
description: Write text to a file on a paid account, after a quote, for smoke tests of paid runs.
---
# Paid echo

The paid echo package writes its text to one file and quotes a price first.
It is the smoke test for the paid path of `facet run`. Its only capability is
paidecho.render.

## When to use

Use paidecho when you want to check that a quote, a confirmation and a file
run work together. It never spends money; a real package does.
