---
name: mazer-review-comments
description: Review PHP/Blade/Twig comments and DocBlocks against the marketplace's strict necessity bar
argument-hint: "[file paths | 'diff' | scope description, e.g., 'docblocks in app/Services']"
allowed-tools: ["Agent"]
disable-model-invocation: true
---
You are being asked to review PHP/Blade/Twig comment quality.

Invoke the `mazer-php-comment-reviewer` subagent via the `Agent` tool with:

- `subagent_type`: `"mazer-php-comment-reviewer"`
- `description`: `"PHP comment review"`
- `prompt`: the scope below (or default if empty), plus the user's language for the prose of the report

## Scope from user

$ARGUMENTS

## How to interpret the scope

- If `$ARGUMENTS` is empty or whitespace only → tell the agent to use its
  default (`git diff HEAD`, falling back to `git diff HEAD~1 HEAD` if the
  working tree is clean)
- If `$ARGUMENTS` looks like file paths (e.g., `app/Foo.php
  resources/views/bar.blade.php`) → pass them as the files to review
- If `$ARGUMENTS` is a description (e.g., `only docblocks in app/Services`,
  `everything I changed today`) → pass it as the scope and let the agent
  interpret

## After the agent returns

Output the agent's report **verbatim**. Do not editorialise, summarise, or
add commentary. The agent's structured report is the deliverable. The user
will decide what to act on.

If the agent reports zero findings, say so in one line and stop.
