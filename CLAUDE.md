# Vinyl

## Issues

- Work is tracked in GitHub issues. Each section of [docs/TODO.md](docs/TODO.md) (each
  milestone, the alpha, the future backlog, the completion artifacts) has a tracking issue with
  the label `tracking`, and each item is a sub-issue of it. The issue holds the status; the
  TODO file holds the design and the evidence.
- Start work from an open issue. If there is none, open one first, as a sub-issue of its
  tracking issue, with its section's GitHub milestone, and add its line to TODO.md.
- A PR names its issue on its first line: `Fixes #N` closes it when the PR merges into `main`,
  and `Part of #N` leaves it open. Write `Fixes #N` with no colon, one for each issue. Follow
  `.github/pull_request_template.md`.
- A PR that finishes an item turns its line in TODO.md from `[#N][N]` into `Done:` with a note
  of the evidence.
- An item that waits on something outside this repository (a Vx fix, hardware) gets the label
  `blocked`, and the issue says what it waits for.
- A new [FRICTION.md](docs/FRICTION.md) entry gets an issue too, with the label `friction`, as a
  sub-issue of #109. It closes when the entry moves to FIXED.
