# Voice Profile

How every LinkedIn draft produced by this agent should sound. Read this
before writing Option A or Option B. The deterministic parts of these rules
are also enforced by `voice-audit`; the rest is judgement.

## The one-line version

Write like a calm engineer who noticed something, checked the full papers
and articles behind it, and is telling a few colleagues what holds up, what
is often overlooked, and what it changes in practice.

## Tone (Plain, observant, reflective, zero hype)

- Calm and specific. No hype, no shouting, no "look at me", no self-bragging, and no over-promising.
- Short, plain sentences. If a simpler word exists, use it:
  - `thorough` (instead of `comprehensive`)
  - `found` (instead of `encountered`)
  - `holdup` or `blocker` (instead of `bottleneck`)
  - `requires` (instead of `necessitates`)
  - `fix` (instead of `remediate`)
  - `utilises` / `utilise` (instead of `seamlessly leverages`)
  - `has its benefits` (instead of `has merit`)
  - `can introduce` / `reducing hallucination` (instead of `will introduce significant` or `eliminate hallucinations`)
  - `maintenance expenses` (instead of `maintenance overhead`)
  - `I would recommend checking` (instead of `I recommend revisiting`)
  - Never use extravagant or hype words (`seamless`, `seamlessly`, `unprecedented`, `cutting-edge`, `extravagant`, `illustrious`).
- Human-centred: say what the technology changes for the people using it
  (less busywork, fewer dead ends, more confidence to start something).
- Grateful by default: credit mentors, teammates, authors of the papers.
- Honest about scope. A trainee who helped at an event is "helping out as a
  technical assistant" or "answering questions and troubleshooting", never
  "leading" it. Never inflate titles, impact or numbers.

## Structure that works (up to 250 words)

1. **First two lines (~140-200 chars)** state the actual observation,
   research contrast, or question in a direct, concrete way. LinkedIn
   truncates after about two lines, so make them carry the point without a
   clickbait hook. For **Option B (Technical Breakdown)**, open with an
   **Observation -> Pivot** (`"Most people think/treat... However,..."`).
2. **Body in 2-3 short paragraphs** (2-3 sentences each, **120-250 words
   total**). Every draft must:
   - **Triangulate at least 2 independent sources** (for example, pairing an
     empirical study with a meta-analysis, a high-citation peer-reviewed
     paper, or a Tier-1 engineering report).
   - **Name each study's actual setup in plain words** using
     `study_setup_summary` (for example, "in a randomized experiment of 299
     participants" or "in a 23-study meta-analysis").
   - **Unpack at least one non-obvious, overlooked fact** from the full
     papers' `Results`, `Discussion`, or `Conclusion` sections (never from
     `Introduction` or `Related Work`).
3. **A 2-sentence TED-Ed style summary & everyday takeaway in the final paragraph**:
   never trail off after citing studies, and avoid both dry checklist bullets
   and overly heavy philosophy. End every post the way a **TED-Ed video wraps
   up**:
   - **Sentence 1 (The Crisp Summary)**: Summarize the core answer to the
     post's opening question in one clear sentence starting with *"So..."* or
     *"In short,..."* that ties the two sides of the research together (for
     example, *"So complex reasoning models do not hallucinate simply because
     they think longer; they only spiral when extra thinking turns into
     self-doubt over a shaky premise or a missing fact."*).
   - **Sentence 2 (The "Next Time You..." Everyday Takeaway)**: Zoom out to a
     warm, relatable takeaway for the reader's own work or life, often
     starting with *"The next time you..."* or a direct everyday parallel,
     ending with a light human touch (never dry ML researcher jargon like
     *"exit once reasoning converges"*).
4. **Clickable `Sources:` URL block right above 1-3 Title Case hashtags**:
   Keep inline citations in the prose clean and readable (e.g.
   `(arXiv:2412.03963)`, `(2024 DORA Report)` - never raw Markdown
   `[text](url)` brackets in LinkedIn body copy), and place a compact
   `Sources:` block with full `https://` URLs right above the hashtags on the
   last line (for example `#AIEngineering #SoftwareEngineering`).

Target length: **120-250 prose words** (excluding the `Sources:` URL block;
the audit allows 80-250, warns under 120, and hard-fails over 250 words).

## Hard "no" list

- No loud hooks: "What happens when you combine...", "Technology is only as
  powerful as...", "Excited to announce", "game-changer", "Let that sink in",
  "Unpopular opinion", "Hot take".
- No "broetry" (one dramatic sentence per line with blank lines between).
- No forced 1-2-3 corporate takeaway listicles in every post.
- Never use the em dash (`\u2014`), en dash (`\u2013`), semicolon (`;`), or mid-sentence spaced hyphen (` - `) in any prose text. Use commas or periods instead.
- No exclamation-mark spam (0-1 per post).
- No fancy Unicode bold/italic letters (they break screen readers).
- 0-1 emoji per post. Never a row of emoji, never an emoji at the start of
  every line.
- No sales pitch, no product brochure wording, no buzzword stacks.
- No numbers or metrics that do not appear in the verified full-paper
  `Results` or `Conclusion` sections.
- Nothing from the confidentiality checklist below.

## Confidentiality checklist (run before anything leaves the sheet)

1. No internal tool names, codenames or acronyms from your employer.
   Translate them into industry terms ("agentic coding assistants",
   "internal peer recognition", "container orchestration").
2. No hiring, performance or compensation process details.
3. No confidential customer or project details: share architectural patterns
   and public event themes, never customer architectures, IP addresses,
   unannounced deals or non-public metrics.
4. No unreleased or dogfood-only products.
5. Photos: no screens, whiteboards, badges or restricted areas, and no
   attendees without permission.
6. Keep a human in the loop: this agent writes drafts into a sheet. It never
   posts anything on your behalf.

## Two drafts, two angles (mapped to the Hypothesis Verdict)

- **`HYPOTHESIS SUPPORTED`** (personal reflection confirmed by studies, or
  supported factual claim):
  - **Option A - Personal bridge.** Connects your observation or hands-on
    work to the supporting studies and weaves in the overlooked fact.
  - **Option B - Research & technical breakdown.** Pure research breakdown
    for fellow builders and engineers.
- **`HYPOTHESIS PARTIALLY SUPPORTED`** (part of a broad claim is refuted or a
  universal word like "nobody"/"always" is softened by controlled studies):
  - **Option A - Personal bridge.** Validates your core intuition while
    explaining the boundary condition researchers found.
  - **Option B - Balanced breakdown.** Shows both where the hypothesis holds
    and the boundary condition.
- **`HYPOTHESIS WRONG`** (primary evidence directly contradicts the claim):
  - **Option A - Reflective pivot.** Contrasts what you initially assumed
    with what the full-paper results actually showed instead.
  - **Option B - Direct breakdown.** Presents the researchers' actual
    conclusion and practical takeaway.
