# Workflow

What happens, step by step, when you type
`/hunch-quencher <your hypothesis or thought>` in Claude Code (or when
the subagent is delegated the same task). The agent's exact instructions are
in [`.claude/skills/hunch-quencher/SKILL.md`](../.claude/skills/hunch-quencher/SKILL.md);
this page explains the *why* and shows what each tool returns.

```mermaid
sequenceDiagram
    participant U as You
    participant C as Claude (skill)
    participant S as research_engine.py
    participant W as Web APIs (arXiv HTML/PDF, OpenAlex, Feeds)
    participant G as Sheet / CSV

    U->>C: /hunch-quencher "AI gives us confidence to try unfamiliar tasks"
    C->>S: doctor
    S-->>C: backend = gspread | local, pdf_extractor
    C->>S: check-premise --claim ... --supporting-query ... --neutral-query ... --counter-query ...
    S->>W: 3-way search + full-paper HTML/PDF download (>=1,200 words)
    S-->>C: recommended_verdict, their_conclusions (Intro/Related Work stripped, study_setup_summary, evidence_strength_score)
    C->>S: search-articles --query ...
    S->>W: 33 RSS feeds, HN Algolia, Crossref journals
    S-->>C: candidate articles (JSON)
    C->>S: verify-urls --urls ...
    S->>W: GET each URL
    S-->>C: status, title, description, tier
    C->>C: draft Option A + Option B (120-250 words, >=2 sources, study setup, overlooked fact, conclusion)
    C->>S: voice-audit --text ... --evidence-corpus ...
    S-->>C: passed / issues / warnings
    C->>S: write-to-sheet --json-file output/payload.json
    S->>G: new or reused row (#Rnn) with [Hypothesis Check] summary
    S-->>C: topic_id, row, URL / paths
    C-->>U: verdict, comparison, sources, both drafts, where it went
```

## Step 0 - `doctor`

Confirms the script runs, which backend will receive the row, and which PDF
extractor is available (`pdftotext`, `pypdf`, or `html-only`).

## Step 1 - 3-Way Balanced Hypothesis Check (`check-premise`)

Instead of running a single biased search query or relying on 150-word
abstracts, `check-premise` runs three searches (`supporting_query`,
`neutral_query`, `counter_query`) and downloads the **full HTML (`arxiv.org/html`,
`ar5iv`) or Open-Access PDF** of every candidate paper:

1. **Full-text verification (`>= 1,200` words)**: Paywalled or abstract-only
   papers are dropped automatically (`is_oa:true` on OpenAlex).
2. **`Introduction` and `Related Work` stripped**: Prevents pulling numbers
   that the authors were merely citing from someone else's paper.
3. **Section parsing (`paper_sections`)**: Splits the body into
   `methodology_excerpt`, `results_excerpt`,
   `discussion_and_limitations_excerpt`, and `conclusion_excerpt`.
4. **Study setup & evidence ranking**: Extracts `study_setup_summary` (for
   example, `"randomized experiment (299 participants)"` or `"meta-analysis /
   systematic review (23 studies)"`) and sorts by `evidence_strength_score`.
5. **Anti-force-fit guard (`force_fit_warning`)**: Flags any paper with `<40%`
   core topic overlap or missing domain anchor terms so out-of-domain papers
   are never stretched to fit.
6. **Fair Verdict Classification**:
   - `HYPOTHESIS SUPPORTED`: Personal reflections confirmed by studies, or
     factual claims backed by primary papers without refutation (using
     `supports_with_caveat_or_trap` papers for the **Overlooked Fact**).
   - `HYPOTHESIS PARTIALLY SUPPORTED`: When controlled/blind studies refute
     part of a broad claim or soften a universal word (`"nobody"`, `"always"`,
     `"never"`).
   - `HYPOTHESIS WRONG`: When primary evidence directly contradicts the core
     claim.

You can also inspect any single paper in full via:
```bash
python3 scripts/research_engine.py read-paper --url "https://arxiv.org/abs/2412.03963"
```

## Step 2 - Find engineering articles (`search-articles`)

Merges 33 curated RSS/Atom feeds, the Hacker News index filtered to
allowlisted domains, and Crossref practitioner journals (`Communications of
the ACM`, `ACM Queue`, `IEEE Software`, `IEEE Spectrum`).

## Step 3 - Verify (`verify-urls`)

`verify-urls` fetches every chosen link and returns HTTP status, final URL,
`<title>`, meta description, a text excerpt, and whether the domain is
allowlisted. Only `"verified": true` entries may be cited.

## Step 4 - Draft (120-250 words)

Claude reads `config/voice_profile.md` and `config/author_profile.md`, then
writes Option A (personal bridge) and Option B (research & technical
breakdown), each **120-250 words**:

- **Triangulate `>= 2` independent sources**.
- **Name each study's setup in plain words** (`study_setup_summary`).
- **Unpack an Overlooked / Non-Obvious Fact** from the full papers' `Results`
  or `Conclusion` sections.
- **Land a clear, practical conclusion** in the final paragraph + 1-3 Title
  Case hashtags.

## Step 5 - Audit (`voice-audit`)

`voice-audit` is deterministic and enforces both voice and evidence rules:

| Check | Result |
| --- | --- |
| Forbidden term regexes (`forbidden_terms.txt` + `.local.txt`) | issue |
| Loud influencer phrases | issue |
| Length outside 80-250 words | issue (80-119 warns; target 120-250) |
| Fewer than 2 distinct sources (`min_sources: 2`) | issue |
| Missing plain-English study setup wording (`require_study_setup: true`) | issue |
| Quantitative metric in draft not found in verified evidence corpus (`verify_metrics: true`) | issue |
| More than 2 exclamation marks | issue (2 warns) |
| More than 3 emoji | issue (2-3 warn) |
| Fancy Unicode bold/italic letters | issue |
| Any em dash (U+2014) | issue |
| 0 or more than 3 hashtags, lowercase hashtags | warning |
| "Broetry" spacing, 1-2-3 listicles | warning |

Issues block `write-to-sheet` (exit code 2).

## Step 6 - Write (`write-to-sheet`)

Re-runs `voice-audit` on both drafts (checking draft metrics against the
payload's `findings`, `overlooked_fact`, `their_conclusion`, and cached full
papers), prepends the `[Hypothesis Check: <VERDICT>]` block into `Key
Findings`, and writes the row to Google Sheets or `output/topic_backlog.csv`
+ `output/drafts/`.
