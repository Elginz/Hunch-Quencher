# Hunch-Quencher

Test a hunch fairly against real, full-text papers to quench your curiosity.

Give Hunch-Quencher any question, hunch, or claim. It searches open-access papers and credible engineering sources across three balanced angles (supporting, neutral, and counter), reads the **full HTML or PDF text** (dropping paywalled or abstract-only hits), strips out Introduction and Related Work sections so metrics only come from real Results and Conclusions, and returns **both**:

- A **short curiosity brief** with a fair verdict (`Supported`, `Partially Supported`, or `Wrong`), what holds up, where it breaks down, one overlooked fact, and verified links.
- A **shareable social post draft** (120 to 250 words) checked by a deterministic plain-English voice and evidence linter.

Works with **any AI API key** (Google Gemini, OpenAI, Anthropic Claude, or any OpenAI-compatible endpoint like OpenRouter, Groq, or local Ollama) using only the **Python 3.9+ standard library**.

---

## How It Works

```mermaid
flowchart LR
    H["Your hunch or curiosity"] --> Q["1. Plan 3 balanced queries<br/>Supporting, Neutral, Counter"]
    Q --> S["2. Read full open-access papers<br/>arXiv, OpenAlex, whitepapers, RSS"]
    S --> F["3. Strip Intro & Related Work<br/>Verify HTTP 200 URLs"]
    F --> B["4. Fair verdict + Short brief<br/>+ Shareable post draft"]
    B --> L["5. Deterministic voice & metric linter<br/>Auto-fix pass + save to output/"]
```

1. **Balanced 3-way search**: Turns your hunch into supporting, neutral, and counter queries so the tool does not just hunt for confirmation.
2. **Full-text only (no abstract guessing)**: Downloads full HTML or PDF papers (`>= 1,200` words) from arXiv, OpenAlex (`is_oa:true`), and free whitepapers. Paywalled or abstract-only hits are dropped automatically.
3. **Real results only**: Strips `Introduction` and `Related Work` before checking numbers so background quotes do not get mistaken for study findings.
4. **Fair verdict + brief + post draft**: Gives an honest verdict (`Supported`, `Partially Supported`, or `Wrong`), explains each study's setup in plain words, highlights one overlooked fact, and drafts a calm, hype-free shareable post.
5. **Deterministic audit**: Verifies that the draft cites at least 2 independent verified URLs, names the study setup, avoids AI-slop buzzwords, and only quotes metrics found in the papers' Results or Conclusion sections.

---

## Quick Start

**Requirements**: Python `3.9+` (no `pip install` needed for the core CLI).

### 1. Clone the repo

```bash
git clone https://github.com/Elginz/Hunch-Quencher.git
cd Hunch-Quencher
```

### 2. Add your AI API key

Run the interactive setup once (it saves your key into a git-ignored `.env` file):

```bash
python3 quench.py --setup
```

Or copy `.env.example` to `.env` and paste **any one** key:

```bash
cp .env.example .env
```

- **Google Gemini**: set `GEMINI_API_KEY` (default model: `gemini-2.5-flash`)
- **OpenAI**: set `OPENAI_API_KEY` (default model: `gpt-4o-mini`)
- **Anthropic Claude**: set `ANTHROPIC_API_KEY` (default model: `claude-3-5-sonnet-latest`)
- **Ollama / OpenRouter / Groq / any OpenAI-compatible API**: set `OPENAI_BASE_URL`, `OPENAI_API_KEY`, and `HQ_MODEL`

### 3. Test a hunch

```bash
python3 quench.py "Does overthinking make reasoning models hallucinate more?"
```

The brief and shareable post draft print right in your terminal and save to `output/YYYY-MM-DD-<topic>.md`.

---

## Handy Commands

- **Interactive prompt** (asks for your hunch):
  ```bash
  python3 quench.py
  ```
- **Try the paper search for free with no API key**:
  ```bash
  python3 quench.py --dry-run "Most production outages are triggered by routine changes"
  ```
- **Pick a specific provider or model on the fly**:
  ```bash
  python3 quench.py --provider openai --model gpt-4o "Does spaced repetition beat rereading for long-term recall?"
  ```
- **Run with a local Ollama model**:
  ```bash
  python3 quench.py --provider openai-compatible --base-url http://localhost:11434/v1 --model llama3.1 "Do daily standups reduce delivery time?"
  ```
- **Check your local setup and PDF reader**:
  ```bash
  python3 scripts/research_engine.py doctor
  ```

---

## Optional Customization

- **Personal background for post drafts**: Copy `config/author_profile.example.md` to `config/author_profile.md` (git-ignored) to tailor the shareable post to your work or interests.
- **Voice and writing rules**: Edit `config/voice_profile.md` or copy `config/settings.example.json` to `config/settings.json` (git-ignored) to adjust word counts, minimum sources, or strictness.
- **Private blocklist**: Copy `config/forbidden_terms.local.example.txt` to `config/forbidden_terms.local.txt` (git-ignored) to prevent confidential client or project names from ever appearing in drafts.
- **PDF reading**: Automatically uses `pdftotext` (`poppler-utils`) if installed. Otherwise, run `pip install pypdf` for pure-Python PDF extraction.
- **Agent / Claude Code & Google Sheets**: Optional skill definitions live under `.claude/` and optional spreadsheet logging instructions live in [docs/GOOGLE_SHEETS_SETUP.md](docs/GOOGLE_SHEETS_SETUP.md).

---

## Running Tests

All unit tests run offline with zero API calls:

```bash
python3 -m unittest discover -s tests -v
```

---

## License

MIT License. See [LICENSE](LICENSE).
