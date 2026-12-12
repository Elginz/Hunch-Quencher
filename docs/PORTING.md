# Using the agent outside Claude Code

The agent is three things: a `SKILL.md` (the instructions), a Python script
(the tools), and two Markdown profiles (voice and author). Any agent runtime
that can read Markdown instructions and run shell commands can drive it.

## Claude Code (reference setup)

Already wired up:

- `/hunch-quencher <thought>` - `.claude/skills/hunch-quencher/SKILL.md`
- Automatic voice guidance - `.claude/skills/linkedin-voice/SKILL.md`
- Subagent - `.claude/agents/hunch-quencher.md`
- Permissions - `.claude/settings.json`
- Project memory - `CLAUDE.md`

To make the skills available in every project rather than only this one,
copy `.claude/skills/*` to `~/.claude/skills/` and
`.claude/agents/hunch-quencher.md` to `~/.claude/agents/`, then set
`HQ_*` environment variables (or an absolute `--config` path) so the script
finds your settings from any working directory.

## Other runtimes that read `SKILL.md`

The skill files follow the open Agent Skills layout (`<name>/SKILL.md` with
`name` and `description` front matter). Runtimes that support it can load the
folders directly; copy `.claude/skills/hunch-quencher` and
`.claude/skills/linkedin-voice` into the runtime's skills directory, for
example:

| Runtime | Typical skills directory |
| --- | --- |
| Gemini CLI | `.gemini/skills/` (project) or `~/.gemini/skills/` |
| Antigravity | `~/.gemini/config/skills/` |
| Codex CLI | `.codex/skills/` or `~/.codex/skills/` |

Check the runtime's documentation for the exact path; the content of the
files does not change. Two things to adjust when porting:

1. **Argument placeholder.** Claude Code replaces `$ARGUMENTS` with the text
   after the slash command. If your runtime uses a different placeholder (or
   none), edit the first line of the skill body.
2. **Tool names.** `allowed-tools` lists Claude Code tool names (`Bash`,
   `Read`, `WebFetch`, ...). Other runtimes ignore unknown front-matter keys,
   so this is harmless, but you may want to translate it to the local
   permission system.

## Any LLM, by hand

You can run the pipeline with no agent framework at all:

1. Run `check-premise`, `read-paper`, and `search-articles`, then paste the JSON into your chat.
2. Paste `config/voice_profile.md` and `config/author_profile.md`.
3. Ask the model for Option A and Option B (120-250 words each, naming study setups and citing >= 2 sources).
4. Run `voice-audit` on each draft; iterate until `status == "PASS"`.
5. Fill `templates/payload.example.json` and run `write-to-sheet`.

## Scheduling

To work through queued topics automatically (for example every Monday),
pre-fill rows with Status = `Queued` and run the agent with no arguments on a
schedule. In Claude Code this can be a scheduled task that invokes the skill;
elsewhere, a cron job that calls your runtime's CLI with the prompt
"Run the linkedin-researcher skill with no arguments".
