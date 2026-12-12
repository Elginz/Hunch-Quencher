# CLAUDE.md

This repository is a **Hunch-Quencher agent**: the user shares a
hypothesis or rough thought, and the agent compares it fairly against
full-text research papers (`arXiv`, `OpenAlex`) and credible engineering
articles, verifies every link, writes two LinkedIn drafts (Option A and
Option B, 120-250 words each) in the author's calm voice, audits them for
confidentiality, tone, and evidence quality, and writes the result into a
Google Sheet (or a local CSV). The agent never posts anything; a human
reviews the sheet.

## The one thing to know

Everything deterministic lives in one script, run from the repo root:

```bash
python3 scripts/research_engine.py <command> [...]
```

Commands: `doctor`, `check-premise`, `search-google-whitepapers`, `read-paper`,
`search-papers`, `search-arxiv`, `search-openalex`, `search-articles`,
`verify-urls`, `voice-audit`, `read-backlog`, `init-sheet`, `write-to-sheet`,
`check-sources`. All print JSON. `write-to-sheet` exits with code 2 when the
voice and evidence audit fails; fix the drafts instead of forcing.

## How the pieces fit

- `.claude/skills/hunch-quencher/SKILL.md` - the 7-step pipeline. It is
  the `/hunch-quencher <thought>` slash command.
- `.claude/skills/plain-voice/SKILL.md` - voice and evidence rules Claude
  loads whenever LinkedIn copy is being written.
- `.claude/agents/hunch-quencher.md` - the same pipeline as a subagent
  (for "use the hunch-quencher subagent to ...").
- `config/voice_profile.md`, `config/author_profile.md` - how drafts must
  sound and who they are written as. Read both before drafting.
- `config/sources.json` - allowlisted domains, RSS feeds, Crossref journals.
- `config/forbidden_terms.txt` (+ git-ignored `forbidden_terms.local.txt`) -
  regexes the audit rejects.
- `config/settings.json` (git-ignored; copy from `settings.example.json`) -
  spreadsheet ID, backend, credential paths, length and evidence limits.
- `docs/` - workflow, sheet schema, Google Sheets setup, porting notes.

## Rules for working in this repo

1. Use `check-premise` (and `search-google-whitepapers` / `read-paper`) so free, ungated Google whitepapers and Open-Access Google Research / DeepMind papers are searched FIRST, every cited paper is full-text verified (`>= 1,200` words) with `Introduction` and `Related Work` excluded, hypotheses are evaluated fairly without confirmation bias (`HYPOTHESIS SUPPORTED`, `HYPOTHESIS PARTIALLY SUPPORTED`, or `HYPOTHESIS WRONG`), and any paper where `force_fit_warning` is non-null is discarded.
2. Cite only sources returned by `verify-urls` with `"verified": true`.
   Never invent papers, authors, numbers or quotes. Format all references and citations as clickable hyperlinks across Chat (Markdown links), LinkedIn Drafts (`Sources:` URL block above hashtags), and the Google Sheet (`textFormatRuns`).
3. Follow `config/voice_profile.md`: plain English, **120-250 prose words** (hard
   max 250, excluding the `Sources:` URL block), calm first two lines, `>= 2` triangulated sources, plain-English
   study setups, an overlooked fact from `Results` or `Conclusion`, a **2-sentence TED-Ed style summary & everyday takeaway** in the final paragraph, a `Sources:` URL block right above 1-3 Title Case hashtags, 0-1 emoji, honest
   scope, and never use the em dash (U+2014) in any text.
4. Never write internal tool names, customer or project codenames, unreleased
   products, or compensation/hiring details into a draft.
5. Never read `credentials/`, never commit `config/settings.json`,
   `credentials/`, `output/` or `.cache/`.
6. Keep the script standard-library first for research and auditing (`arXiv`
   HTML full text works with Python stdlib; PDF fallback uses `pdftotext` if
   on `PATH` or `pypdf` if installed); Google Sheets access goes through
   `gspread` and must keep working when it is not installed (local CSV
   fallback).
7. Run `python3 -m unittest discover -s tests` after changing the script.
   Tests are offline; do not add tests that need the network.
8. Style: 4-space Python, type hints, docstrings on public functions, JSON out.
