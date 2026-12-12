---
name: plain-voice
description: Voice, plain-voice word swaps, evidence, and confidentiality rules for writing or editing any LinkedIn copy for this author (posts, comments, headline, About section). Calm, observant, plain-English tone; 120-250 words; >=2 triangulated sources with plain-English study setups; overlooked fact from full-paper Results/Conclusion; TED-Ed style final wrap-up; honest scope; zero em dashes, en dashes, semicolons, or mid-sentence spaced hyphens.
user-invocable: false
---

# LinkedIn voice & plain-voice (quick reference)

The full guide is `config/voice_profile.md`, and the author context is
`config/author_profile.md`. Read both when writing anything longer than a
sentence. The essentials:

- Calm, specific, plain English. Short sentences. No hype, no over-promising, and no self-bragging.
- **Plain word swaps (`plain-voice`)**:
  - `thorough` (instead of `comprehensive`)
  - `found` (instead of `encountered`)
  - `holdup` or `blocker` (instead of `bottleneck`)
  - `requires` (instead of `necessitates`)
  - `fix` (instead of `remediate`)
  - `utilises` / `utilise` (instead of `seamlessly leverages`)
  - `has its benefits` (instead of `has merit`)
  - `can introduce` / `reducing hallucination` (instead of over-promising like `will introduce significant` or `eliminate hallucinations`)
  - `maintenance expenses` (instead of `maintenance overhead`)
  - `I would recommend checking` (instead of `I recommend revisiting`)
  - Never use hype words (`seamless`, `seamlessly`, `unprecedented`, `cutting-edge`, `extravagant`, `illustrious`).
- First two lines carry the real point without clickbait or rhetorical hooks. For **Option B (Technical Breakdown)**, open with an **Observation -> Pivot** (`"Most people think/treat... However,..."`).
- 2-3 sentence paragraphs (**120-250 prose words total**, hard max 250 words, excluding the `Sources:` URL block), with no one-line "broetry" and zero numbered `1. 2. 3.` listicles.
- Triangulate **at least 2 independent sources** (prioritizing free, ungated Google whitepapers and Open-Access Google Research / DeepMind papers first), name each **study's actual setup in plain words** (e.g., "in a randomized experiment of 299 participants"), and unpack **at least one non-obvious, overlooked fact** from the full papers' `Results` or `Conclusion` sections.
- End every post with a **2-sentence TED-Ed style summary & everyday takeaway** in the final paragraph:
  - **Sentence 1 (The Crisp Summary)**: Summarize the core answer to the post's opening question in one clear sentence starting with *"So..."* or *"In short,..."* that ties the two sides of the research together.
  - **Sentence 2 (The "Next Time You..." Everyday Takeaway)**: Zoom out to a warm, relatable takeaway for the reader's own work or life (often starting with *"The next time you..."*), ending with a light human touch (never dry ML researcher jargon like *"exit once reasoning converges"*, and never overly heavy philosophy).
- Include a compact `Sources:` block with full `https://` reference URLs right above the 1-3 Title Case hashtags.
- Honest scope: a trainee helps, assists, troubleshoots, learns alongside mentors. Never "led" unless literally true.
- Credit mentors, teammates and authors.
- 0-1 emoji, 0-1 exclamation marks, 1-3 Title Case hashtags.
- **Strict punctuation (`plain-voice`)**: Never use the em dash (`\u2014`), en dash (`\u2013`), semicolon (`;`), or mid-sentence spaced hyphen (` - `) in prose. Use commas or periods instead.
- No internal tool names, codenames, customers, unreleased products, compensation or hiring details. Translate internal terms into industry ones.
- Numbers only from verified full-paper `Results` or `Conclusion` sections.

Check any draft with:

```bash
python3 scripts/research_engine.py voice-audit --text "<draft>"
```
