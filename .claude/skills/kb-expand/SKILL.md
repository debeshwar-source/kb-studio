---
name: kb-expand
description: Stage 2+. Expand one topic from an approved KB page into its own page.
---
# Expand one topic
1. Load the `kb-standard` skill.
2. Read the parent page and `kb/facts.md`. Do not repeat what the parent says;
   go one level deeper.
3. Use the `explorer` subagent for the code under the topic's paths and their direct callers and
   callees (one call per sub-area). Read a file yourself only to confirm a citation.
4. Write `kb/pages/<id>.md` with the id, parent and level given in the prompt.
5. `expandable` is required and must list 2 to 6 children, each with `paths`. Pick the
   distinct parts of this topic a new joiner would want explained next. Go finer than the
   parent did: if the topic is already a single function, list its branches, edge cases,
   data shapes, error handling or callers. Never leave it empty.
