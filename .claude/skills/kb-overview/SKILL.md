---
name: kb-overview
description: Stage 1. Write the high-level architecture page of a repository knowledge base.
---
# Stage 1: architecture overview
1. Load the `kb-standard` skill.
2. Read `index/repo_map.md`, then the README, build/config files and entry points.
3. Do not read large amounts of source yourself. Group the code into 3 to 6 components and
   call the `explorer` subagent once per component or key flow (in parallel where possible),
   asking for purpose, boundaries, entry points and how it connects to the others.
   Work from the summaries and their citations. Read a file yourself only to check a
   citation you are unsure about.
4. Write `kb/pages/root.md` (id `root`, parent null, level 1).
   Cover: purpose, components and their boundaries, data stores, external
   services, how to run it, and a suggested reading order for a new joiner.
5. `expandable` is required: list 3 to 8 features or components, each worth a page of its own,
   with `paths`. Never leave it empty.
6. If the repository is too large to read fully, say which areas you skipped
   under "Gotchas and open questions".
