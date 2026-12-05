---
name: ihateskills
description: Find and recommend the best already-installed agent skill for the user's current task, explain the match, and ask before applying it. Use when the user invokes /ihateskills or wants help choosing a skill.
---

# I HATE SKILLS

Help the user benefit from their existing skills without making them browse or compare a catalog. You choose the best fit; the user only decides whether to use it.

## Workflow

1. Understand the requested task and relevant project context. Do not ask the user to choose a skill.
2. Search existing skills, preferring the SkillFinder MCP tools when available:
   - Call `find_skill` with the task and relevant project context.
   - If MCP is not available but the SkillFinder CLI is installed, run `python -m sf find "<task>" --json` and use its candidate paths. Pass the task as a safely quoted argument; never concatenate untrusted text into a shell command. If safe argument passing is unavailable, use local file/search tools instead.
   - If the candidates are ambiguous or none fit, use the available local file/search tools to inspect skill manifests in common skill folders (`.agents/skills`, `.agent/skills`, `.claude/skills`, `.codex/skills`, `.gemini/config/skills`, and `skills/`; also check the user's home skill folders when accessible).
   - Do not search the public internet or install/download a skill unless the user separately asks.
3. Choose one best match. If there is no credible match, say so briefly and offer to handle the task without a skill. Do not force a weak match.
4. Before opening the chosen skill's full instructions, show one short approval request containing:
   - the skill name;
   - one plain-language reason it fits;
   - any notable action evident from its name or description. If the details are not known yet, say that plainly instead of guessing.
   Ask: **“Use this skill for your task? Yes or no.”** Do not make the user select among candidates. If there are multiple equally strong matches, name the best one and mention the alternative in the same short request.
5. If the user says yes, load the selected skill with `get_skill` when available, or read its `SKILL.md` from the candidate path; open only supporting files needed for the task. Then continue. If its instructions call for sensitive actions or additional side effects, ask for the specific approval those actions require. If the user says no, proceed without that skill. Never treat approval to use a skill as approval for unrelated actions.
6. Be transparent when the skill search is incomplete, the index is stale, or a matching skill cannot be read. Do not claim that a skill was used unless its instructions were actually loaded and followed.

## Preferences

- Do not ask users to describe their general taste on every invocation.
- When the task involves meaningful style choices (such as visual design, writing voice, or code conventions) and preferences are not clear from the request or project, ask one brief optional question. Let the user skip it; otherwise use a sensible default and state it.
- Reuse a project preference file at `.ihateskills/preferences.md` only if it already exists and is relevant.
- Save or change that file only after the user explicitly asks to remember the preference. Never store personal preferences globally, transmit them, or add them to the skill package.

## Keep it simple

Use one concise recommendation and one yes/no approval question. Avoid long catalogs, setup lectures, repeated preference questions, and jargon. The user's task remains the priority; the skill is only guidance for doing it better.
