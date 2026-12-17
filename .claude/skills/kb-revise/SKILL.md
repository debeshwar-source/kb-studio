---
name: kb-revise
description: Recheck a KB page against senior engineer review comments and update it.
---
# Apply review comments
1. Load the `kb-standard` skill.
2. Read the page and `kb/reviews/<id>.open.json`.
3. For EVERY comment, check it against the code. Then:
   - code agrees: fix the page;
   - code disagrees: keep the page accurate and explain the conflict with a
     citation. Do not simply give in;
   - it is intent or history the code cannot show: add it to the page and append
     one line to `kb/facts.md` as `- [<id>] <fact> (senior review)`.
4. Rewrite the page in place, still meeting the standard.
5. Write `kb/reviews/<id>.reply.json`: a list of
   {"comment": "...", "outcome": "fixed|disagreed|recorded", "note": "..."}.
