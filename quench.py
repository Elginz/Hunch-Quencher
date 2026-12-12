#!/usr/bin/env python3
"""Hunch-Quencher: test any hunch fairly against full-text papers to quench curiosity.

Works with any AI API key (Google Gemini, OpenAI, Anthropic Claude, or any
OpenAI-compatible endpoint such as OpenRouter, Groq, or Ollama) using only
the Python 3.9+ standard library.

Quick start:
  python3 quench.py "Does overthinking make reasoning models hallucinate more?"
  python3 quench.py --setup
  python3 quench.py --dry-run "Do standup meetings actually save engineering time?"
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

REPO_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import research_engine as engine  # noqa: E402

VERSION = "1.0.0"

PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "model": "gemini-2.5-flash",
        "label": "Google Gemini (AI Studio)",
    },
    "openai": {
        "env_key": "OPENAI_API_KEY",
        "model": "gpt-4o-mini",
        "label": "OpenAI",
    },
    "anthropic": {
        "env_key": "ANTHROPIC_API_KEY",
        "model": "claude-3-5-sonnet-latest",
        "label": "Anthropic Claude",
    },
    "openai-compatible": {
        "env_key": "OPENAI_API_KEY",
        "model": "gpt-4o-mini",
        "label": "OpenAI-compatible (OpenRouter, Groq, Ollama, etc.)",
    },
}


class LLMError(RuntimeError):
    """Raised when an AI provider call fails or returns an invalid payload."""


def load_dotenv(env_path: Optional[Path] = None) -> dict[str, str]:
    """Read key=value pairs from .env without overriding existing process env vars."""
    path = env_path or (REPO_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key and val:
            loaded[key] = val
            os.environ.setdefault(key, val)
    return loaded


def resolve_llm_config(
    provider_override: str = "",
    model_override: str = "",
    api_key_override: str = "",
    base_url_override: str = "",
) -> dict[str, str]:
    """Detect provider, model, API key, and base URL from flags or environment."""
    provider = (provider_override or os.environ.get("HQ_PROVIDER") or "").strip().lower()
    base_url = (base_url_override or os.environ.get("OPENAI_BASE_URL") or os.environ.get("HQ_BASE_URL") or "").strip()

    if not provider:
        if base_url:
            provider = "openai-compatible"
        elif os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            provider = "gemini"
        elif os.environ.get("OPENAI_API_KEY"):
            provider = "openai"
        elif os.environ.get("ANTHROPIC_API_KEY"):
            provider = "anthropic"

    if not provider:
        return {"provider": "", "api_key": "", "model": "", "base_url": base_url}

    if provider not in PROVIDER_DEFAULTS:
        raise LLMError(
            f"Unsupported provider '{provider}'. Choose one of: {', '.join(PROVIDER_DEFAULTS)}."
        )

    api_key = api_key_override.strip()
    if not api_key:
        if provider == "gemini":
            api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        elif provider == "openai":
            api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
        elif provider == "anthropic":
            api_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
        elif provider == "openai-compatible":
            api_key = (os.environ.get("OPENAI_API_KEY") or os.environ.get("HQ_API_KEY") or "local").strip()

    model = (model_override or os.environ.get("HQ_MODEL") or PROVIDER_DEFAULTS[provider]["model"]).strip()
    if provider == "openai-compatible" and not base_url:
        base_url = "http://localhost:11434/v1"

    return {
        "provider": provider,
        "api_key": api_key,
        "model": model,
        "base_url": base_url,
    }


def interactive_setup(env_path: Optional[Path] = None) -> dict[str, str]:
    """Guide the user through entering an AI API key and optionally saving to .env."""
    path = env_path or (REPO_ROOT / ".env")
    print("\nHunch-Quencher API Key Setup")
    print("----------------------------")
    print("  1. Google Gemini  (GEMINI_API_KEY, default: gemini-2.5-flash)")
    print("  2. OpenAI         (OPENAI_API_KEY, default: gpt-4o-mini)")
    print("  3. Anthropic      (ANTHROPIC_API_KEY, default: claude-3-5-sonnet-latest)")
    print("  4. OpenAI-compatible endpoint (OpenRouter, Groq, Ollama, etc.)")
    choice = input("\nChoose provider [1-4, default 1]: ").strip() or "1"
    mapping = {"1": "gemini", "2": "openai", "3": "anthropic", "4": "openai-compatible"}
    provider = mapping.get(choice, "gemini")

    base_url = ""
    if provider == "openai-compatible":
        base_url = input("Base URL (default http://localhost:11434/v1): ").strip() or "http://localhost:11434/v1"

    env_var = PROVIDER_DEFAULTS[provider]["env_key"]
    prompt_text = f"Paste your {env_var}"
    if provider == "openai-compatible":
        prompt_text += " (leave blank for local Ollama)"
    prompt_text += ": "
    api_key = getpass.getpass(prompt_text).strip()
    if not api_key and provider == "openai-compatible":
        api_key = "local"
    if not api_key:
        raise LLMError("No API key entered. Set an API key in .env or environment variables to run.")

    default_model = PROVIDER_DEFAULTS[provider]["model"]
    model = input(f"Model name [default {default_model}]: ").strip() or default_model

    save = (input(f"Save to git-ignored {path.name} for future runs? [Y/n]: ").strip() or "y").lower()
    if save.startswith("y"):
        lines = [
            "# Saved by Hunch-Quencher setup (git-ignored)",
            f"HQ_PROVIDER={provider}",
            f"HQ_MODEL={model}",
            f"{env_var}={api_key}",
        ]
        if base_url:
            lines.append(f"OPENAI_BASE_URL={base_url}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        print(f"Saved configuration to {path}")

    os.environ["HQ_PROVIDER"] = provider
    os.environ["HQ_MODEL"] = model
    os.environ[env_var] = api_key
    if base_url:
        os.environ["OPENAI_BASE_URL"] = base_url
    return {"provider": provider, "api_key": api_key, "model": model, "base_url": base_url}


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int = 90) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise LLMError(f"AI provider HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"Network error contacting AI provider: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise LLMError(f"AI provider returned non-JSON output: {exc}") from exc


def call_llm(
    config: dict[str, str],
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    expect_json: bool = True,
    timeout: int = 90,
) -> str:
    """Call Gemini, OpenAI, Anthropic, or an OpenAI-compatible API via stdlib HTTP."""
    provider = config["provider"]
    api_key = config["api_key"]
    model = config["model"]
    base_url = config.get("base_url", "")

    if provider == "gemini":
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{urllib.parse.quote(model, safe='')}:generateContent"
        )
        gen_cfg: dict[str, Any] = {"temperature": temperature}
        if expect_json:
            gen_cfg["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        data = _http_post_json(
            url,
            payload,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            timeout=timeout,
        )
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError(f"Gemini returned no candidates: {json.dumps(data)[:300]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            raise LLMError("Gemini returned an empty response.")
        return text

    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 2200,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        data = _http_post_json(
            url,
            payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout=timeout,
        )
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        if not text:
            raise LLMError("Anthropic returned an empty response.")
        return text

    if provider in ("openai", "openai-compatible"):
        root = (base_url or "https://api.openai.com/v1").rstrip("/")
        url = f"{root}/chat/completions"
        payload = {
            "model": model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if expect_json and provider == "openai":
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = _http_post_json(url, payload, headers=headers, timeout=timeout)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"OpenAI-compatible endpoint returned no choices: {json.dumps(data)[:300]}")
        text = (choices[0].get("message", {}).get("content") or "").strip()
        if not text:
            raise LLMError("OpenAI-compatible endpoint returned an empty response.")
        return text

    raise LLMError(f"Unknown provider: {provider}")


def parse_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse a JSON object even if wrapped in Markdown code fences."""
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.S)
    if fence:
        cleaned = fence.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Could not parse JSON from model output: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("Model output JSON was not an object.")
    return parsed


def slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len].strip("-") or "curiosity-brief")


def fallback_queries(hunch: str) -> dict[str, str]:
    tokens = engine._extract_core_tokens(hunch)[:6]
    base = " ".join(tokens) if tokens else hunch[:60]
    return {
        "supporting_query": f"{base} empirical study evidence",
        "neutral_query": f"{base} mechanism controlled experiment",
        "counter_query": f"{base} limitations failure mode counterexample",
        "article_query": " ".join(tokens[:4]) if tokens else base,
        "slug": slugify(hunch),
    }


def plan_queries(
    hunch: str,
    llm_fn: Callable[..., str],
) -> dict[str, str]:
    """Use the user's AI model to create 3 balanced search queries (supporting, neutral, counter)."""
    system_prompt = (
        "You turn a user's curiosity or hunch into unbiased academic and engineering search queries. "
        "Return ONLY valid JSON with keys: supporting_query, neutral_query, counter_query, article_query, slug. "
        "Keep each query short (3 to 7 concrete keywords, no boolean operators or quotes)."
    )
    user_prompt = f"User hunch: {hunch}"
    try:
        raw = llm_fn(system_prompt, user_prompt, temperature=0.1, expect_json=True)
        parsed = parse_json_object(raw)
        fb = fallback_queries(hunch)
        return {
            "supporting_query": str(parsed.get("supporting_query") or fb["supporting_query"]).strip(),
            "neutral_query": str(parsed.get("neutral_query") or fb["neutral_query"]).strip(),
            "counter_query": str(parsed.get("counter_query") or fb["counter_query"]).strip(),
            "article_query": str(parsed.get("article_query") or fb["article_query"]).strip(),
            "slug": slugify(str(parsed.get("slug") or hunch)),
        }
    except Exception:
        return fallback_queries(hunch)


def gather_evidence(
    hunch: str,
    queries: dict[str, str],
    settings: dict[str, Any],
    max_results: int = 5,
    include_articles: bool = True,
) -> dict[str, Any]:
    """Run deterministic full-text paper search, optional article search, and HTTP 200 URL checks."""
    premise = engine.check_premise(
        claim=hunch,
        neutral_query=queries["neutral_query"],
        counter_query=queries["counter_query"],
        supporting_query=queries["supporting_query"],
        max_results=max_results,
        settings=settings,
    )

    articles: list[dict[str, Any]] = []
    if include_articles:
        try:
            art_res = engine.search_articles(
                query=queries["article_query"],
                max_results=max(3, max_results - 1),
                settings=settings,
            )
            articles = art_res.get("results") or []
        except Exception:
            articles = []

    raw_papers: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for bucket in (
        premise.get("google_whitepapers_first") or [],
        premise.get("supporting_evidence") or [],
        premise.get("neutral_evidence") or [],
        premise.get("counter_evidence") or [],
    ):
        for paper in bucket:
            if paper.get("force_fit_warning"):
                continue
            url = (paper.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            raw_papers.append(paper)

    raw_papers.sort(
        key=lambda p: (
            1 if p.get("is_google_free_whitepaper") else 0,
            float(p.get("evidence_strength_score") or 0.0),
        ),
        reverse=True,
    )
    top_papers = raw_papers[:8]

    candidate_urls = [p["url"] for p in top_papers if p.get("url")]
    for art in articles[:4]:
        u = (art.get("url") or "").strip()
        if u and u not in candidate_urls:
            candidate_urls.append(u)

    verified_map: dict[str, dict[str, Any]] = {}
    if candidate_urls:
        try:
            v_res = engine.verify_urls(candidate_urls, timeout=10)
            for item in v_res.get("results") or []:
                if item.get("ok"):
                    verified_map[item.get("url", "")] = item
        except Exception:
            pass

    verified_papers: list[dict[str, Any]] = []
    for p in top_papers:
        if not verified_map or p.get("url") in verified_map:
            verified_papers.append(p)

    verified_articles: list[dict[str, Any]] = []
    for art in articles[:4]:
        if not verified_map or art.get("url") in verified_map:
            verified_articles.append(art)

    # Build verified full-text corpus strictly from Results, Discussion, and Conclusion
    corpus_parts: list[str] = []
    evidence_digest: list[dict[str, Any]] = []
    for p in verified_papers:
        sections = p.get("paper_sections") or {}
        results_text = sections.get("results") or ""
        discussion_text = sections.get("discussion") or ""
        conclusion_text = sections.get("conclusion") or p.get("authors_conclusion") or ""
        metrics = p.get("notable_facts_and_metrics") or []
        corpus_parts.extend([results_text, discussion_text, conclusion_text, " ".join(str(m) for m in metrics)])
        evidence_digest.append(
            {
                "title": p.get("title", ""),
                "url": p.get("url", ""),
                "year": p.get("year") or p.get("published", ""),
                "source": p.get("source", ""),
                "study_setup": p.get("study_setup_summary") or "",
                "stance": p.get("conclusion_stance") or "",
                "full_text_word_count": p.get("full_text_word_count") or 0,
                "authors_conclusion": (conclusion_text or "")[:900],
                "results_excerpt": (results_text or "")[:1100],
                "limitations_excerpt": (discussion_text or "")[:600],
                "verified_metrics": metrics[:8],
            }
        )

    article_digest: list[dict[str, Any]] = []
    for art in verified_articles:
        snippet = art.get("summary") or art.get("excerpt") or ""
        corpus_parts.append(snippet)
        article_digest.append(
            {
                "title": art.get("title", ""),
                "url": art.get("url", ""),
                "domain": art.get("domain", ""),
                "snippet": snippet[:500],
            }
        )

    return {
        "premise": premise,
        "evidence_digest": evidence_digest,
        "article_digest": article_digest,
        "verified_corpus": "\n".join(part for part in corpus_parts if part),
        "dropped_paywalled_or_abstract_only": premise.get("dropped_paywalled_or_abstract_only_count", 0),
        "absolutist_warnings": premise.get("absolutist_warnings") or [],
    }


def _read_optional_config(rel_path: str) -> str:
    p = REPO_ROOT / rel_path
    if p.is_file():
        return p.read_text(encoding="utf-8").strip()
    return ""


def synthesize_brief_and_post(
    hunch: str,
    evidence: dict[str, Any],
    settings: dict[str, Any],
    llm_fn: Callable[..., str],
    max_revisions: int = 1,
) -> dict[str, Any]:
    """Ask the user's AI model for a fair brief + shareable post draft, then run the voice linter."""
    voice_guide = _read_optional_config("config/voice_profile.md")
    author_profile = _read_optional_config("config/author_profile.md")

    system_prompt = (
        "You are Hunch-Quencher, a fair, zero-confirmation-bias research assistant. "
        "You test a user's hunch against full-text empirical papers and credible engineering sources. "
        "NEVER agree with the user just to be polite. Pick the empirically accurate verdict:\n"
        "  - 'Supported': primary conclusions of the strongest studies directly confirm the hunch.\n"
        "  - 'Partially Supported': the hunch captures a real mechanism or edge case, but studies show it is conditional or mixed.\n"
        "  - 'Wrong': controlled experiments or reviews contradict the hunch.\n"
        "  - 'Insufficient Evidence': fewer than 2 relevant verified sources were found.\n\n"
        "CRITICAL GROUNDING & STYLE RULES:\n"
        "1. Only cite URLs and numbers present in the provided verified evidence. Never invent stats or citations.\n"
        "2. Always name each study's setup in plain words (for example: controlled experiment, benchmark, survey, meta-analysis, N participants).\n"
        "3. Surface one specific, overlooked non-obvious fact from the actual Results or Conclusion section.\n"
        "4. Write BOTH a short curiosity brief AND a shareable social post draft (120 to 250 prose words excluding the Sources: block).\n"
        "5. For the social post draft:\n"
        "   - Use calm, plain, conversational English in 2-3 sentence paragraphs (no numbered 1-2-3 listicles, no rhetorical opening questions, no hype words like seamless/unprecedented/cutting-edge/delve/synergy).\n"
        "   - Never use em dashes, en dashes, semicolons, or mid-sentence spaced hyphens (' - '). Use commas or periods instead.\n"
        "   - Never over-promise (say 'can reduce' instead of 'eliminates').\n"
        "   - End with a crisp 2-sentence wrap-up: Sentence 1 starts with 'So...' or 'In short,...' summarizing the answer, and Sentence 2 starts with 'The next time you...' giving a warm everyday takeaway.\n"
        "   - Immediately after the wrap-up, add a compact 'Sources:' block listing 2 to 4 full https:// URLs from the verified evidence, then 3 Title Case hashtags.\n\n"
        "Return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "verdict": "Supported" | "Partially Supported" | "Wrong" | "Insufficient Evidence",\n'
        '  "title": "short plain-English title",\n'
        '  "short_answer": "2-3 plain sentences answering the hunch directly",\n'
        '  "what_holds_up": ["bullet 1", "bullet 2"],\n'
        '  "where_it_breaks_down": ["bullet 1", "bullet 2"],\n'
        '  "overlooked_fact": "1-2 sentences explaining a non-obvious mechanism or number from Results/Conclusion",\n'
        '  "sources": [{"title": "...", "url": "https://...", "study_setup": "...", "takeaway": "..."}],\n'
        '  "social_post": "full shareable 120-250 word draft including Sources: block and 3 Title Case hashtags"\n'
        "}"
    )

    payload_for_llm: dict[str, Any] = {
        "user_hunch": hunch,
        "absolutist_warnings": evidence.get("absolutist_warnings") or [],
        "verified_full_text_papers": evidence.get("evidence_digest") or [],
        "verified_articles": evidence.get("article_digest") or [],
    }
    if author_profile:
        payload_for_llm["optional_author_background"] = author_profile[:1200]
    if voice_guide:
        payload_for_llm["voice_profile_notes"] = voice_guide[:1600]

    user_prompt = json.dumps(payload_for_llm, indent=2, ensure_ascii=False)
    raw = llm_fn(system_prompt, user_prompt, temperature=0.2, expect_json=True)
    result = parse_json_object(raw)

    verified_corpus = evidence.get("verified_corpus") or ""
    post_text = str(result.get("social_post") or "").strip()
    audit = engine.voice_audit(
        post_text,
        settings=settings,
        verified_evidence_corpus=verified_corpus,
    ) if post_text else {"passed": False, "issues": ["Model returned an empty social_post draft."]}

    revisions_used = 0
    while not audit.get("passed") and revisions_used < max_revisions and post_text:
        revisions_used += 1
        repair_prompt = (
            "Your shareable social_post draft failed the deterministic voice and evidence linter.\n"
            f"Issues to fix:\n- " + "\n- ".join(audit.get("issues") or []) + "\n\n"
            f"Current draft:\n{post_text}\n\n"
            f"Verified evidence (use ONLY numbers and URLs from here):\n"
            f"{json.dumps(evidence.get('evidence_digest') or [], ensure_ascii=False)[:3500]}\n\n"
            'Return ONLY valid JSON: {"social_post": "<revised draft fixing every issue above>"}'
        )
        try:
            fixed_raw = llm_fn(system_prompt, repair_prompt, temperature=0.15, expect_json=True)
            fixed_obj = parse_json_object(fixed_raw)
            candidate = str(fixed_obj.get("social_post") or "").strip()
            if candidate:
                post_text = candidate
                result["social_post"] = post_text
                audit = engine.voice_audit(
                    post_text,
                    settings=settings,
                    verified_evidence_corpus=verified_corpus,
                )
        except Exception:
            break

    return {
        "brief": result,
        "audit": audit,
        "revisions_used": revisions_used,
    }


def render_markdown_report(
    hunch: str,
    queries: dict[str, str],
    evidence: dict[str, Any],
    synthesis: dict[str, Any],
    provider_label: str,
) -> str:
    """Format the full curiosity brief and shareable social post draft as clean Markdown."""
    brief = synthesis["brief"]
    audit = synthesis["audit"]
    today = dt.date.today().isoformat()

    lines: list[str] = [
        f"# {brief.get('title') or hunch}",
        "",
        f"- **Date**: {today}",
        f"- **Hunch tested**: {hunch}",
        f"- **Verdict**: **{brief.get('verdict', 'Unknown')}**",
        f"- **Full-text sources checked**: {len(evidence.get('evidence_digest') or [])} papers, {len(evidence.get('article_digest') or [])} articles (dropped {evidence.get('dropped_paywalled_or_abstract_only', 0)} paywalled or abstract-only hits)",
        f"- **AI model**: {provider_label}",
        "",
        "## Short Answer",
        "",
        str(brief.get("short_answer") or "").strip(),
        "",
        "## What Holds Up",
        "",
    ]
    for item in brief.get("what_holds_up") or []:
        lines.append(f"- {item}")

    lines.extend(["", "## Where It Breaks Down (Nuance & Limits)", ""])
    for item in brief.get("where_it_breaks_down") or []:
        lines.append(f"- {item}")

    lines.extend(
        [
            "",
            "## One Overlooked Fact",
            "",
            str(brief.get("overlooked_fact") or "").strip(),
            "",
            "## Verified Sources",
            "",
        ]
    )
    for src in brief.get("sources") or []:
        title = src.get("title") or src.get("url") or "Source"
        url = src.get("url") or ""
        setup = src.get("study_setup") or ""
        takeaway = src.get("takeaway") or ""
        link = f"[{title}]({url})" if url else title
        detail = f" ({setup})" if setup else ""
        suffix = f": {takeaway}" if takeaway else ""
        lines.append(f"- {link}{detail}{suffix}")

    audit_status = "PASSED" if audit.get("passed") else f"WARNINGS ({len(audit.get('issues') or [])})"
    lines.extend(
        [
            "",
            "---",
            "",
            f"## Shareable Social Post Draft (Voice & Evidence Audit: {audit_status})",
            "",
            str(brief.get("social_post") or "").strip(),
            "",
        ]
    )
    if not audit.get("passed") and audit.get("issues"):
        lines.append("### Audit Notes")
        lines.append("")
        for issue in audit.get("issues") or []:
            lines.append(f"- {issue}")
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "### Search Queries Used",
            "",
            f"- Supporting: `{queries.get('supporting_query', '')}`",
            f"- Neutral: `{queries.get('neutral_query', '')}`",
            f"- Counter: `{queries.get('counter_query', '')}`",
            "",
        ]
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="quench.py",
        description="Hunch-Quencher: test a hunch fairly against full-text papers using your own AI API key.",
    )
    p.add_argument("hunch", nargs="*", help="The hunch, claim, or curiosity you want to test.")
    p.add_argument("--setup", action="store_true", help="Interactive wizard to configure your AI API key in .env.")
    p.add_argument(
        "--provider",
        choices=list(PROVIDER_DEFAULTS),
        default="",
        help="AI provider (auto-detected from .env or environment variables if omitted).",
    )
    p.add_argument("--model", default="", help="Override the default model for your chosen provider.")
    p.add_argument("--base-url", default="", help="Custom OpenAI-compatible base URL (for OpenRouter, Groq, Ollama).")
    p.add_argument("--max-results", type=int, default=5, help="Max candidate papers per search angle (default: 5).")
    p.add_argument("--no-articles", action="store_true", help="Skip engineering blog/RSS search and check papers only.")
    p.add_argument("--dry-run", action="store_true", help="Run open-access paper discovery without calling an AI API.")
    p.add_argument("--output", default="", help="Custom output path for the Markdown report.")
    p.add_argument("--no-save", action="store_true", help="Print to terminal only without saving a Markdown file.")
    p.add_argument("--json", action="store_true", help="Print raw JSON result instead of formatted Markdown.")
    p.add_argument("--config", default="", help="Optional path to custom settings.json.")
    p.add_argument("--version", action="version", version=f"Hunch-Quencher {VERSION}")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv()

    if args.setup:
        try:
            interactive_setup()
            return 0
        except LLMError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    hunch = " ".join(args.hunch).strip()
    if not hunch:
        if sys.stdin.isatty():
            hunch = input("What hunch or curiosity do you want to test? ").strip()
        if not hunch:
            build_parser().print_help()
            return 1

    settings = engine.load_settings(args.config or None)

    if args.dry_run:
        queries = fallback_queries(hunch)
        print(f"[1/2] Searching open-access full-text papers for: {hunch}", file=sys.stderr)
        evidence = gather_evidence(
            hunch,
            queries,
            settings=settings,
            max_results=args.max_results,
            include_articles=not args.no_articles,
        )
        print(
            json.dumps(
                {
                    "hunch": hunch,
                    "queries": queries,
                    "full_text_papers": evidence["evidence_digest"],
                    "articles": evidence["article_digest"],
                    "dropped_paywalled_or_abstract_only": evidence["dropped_paywalled_or_abstract_only"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    try:
        llm_cfg = resolve_llm_config(
            provider_override=args.provider,
            model_override=args.model,
            base_url_override=args.base_url,
        )
        if not llm_cfg["provider"] or not llm_cfg["api_key"]:
            if sys.stdin.isatty():
                llm_cfg = interactive_setup()
            else:
                print(
                    "No AI API key found. Run `python3 quench.py --setup` or set one of: "
                    "GEMINI_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY (or OPENAI_BASE_URL).",
                    file=sys.stderr,
                )
                return 1
    except LLMError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    provider_label = f"{llm_cfg['provider']} ({llm_cfg['model']})"
    llm_fn = lambda sys_p, usr_p, **kw: call_llm(llm_cfg, sys_p, usr_p, **kw)

    try:
        print(f"[1/4] Planning balanced 3-way queries via {provider_label}...", file=sys.stderr)
        queries = plan_queries(hunch, llm_fn)

        print("[2/4] Downloading full-text open-access papers and verifying URLs...", file=sys.stderr)
        evidence = gather_evidence(
            hunch,
            queries,
            settings=settings,
            max_results=args.max_results,
            include_articles=not args.no_articles,
        )

        print(
            f"[3/4] Synthesizing brief & post draft from {len(evidence['evidence_digest'])} full papers "
            f"(dropped {evidence['dropped_paywalled_or_abstract_only']} paywalled/abstract-only)...",
            file=sys.stderr,
        )
        synthesis = synthesize_brief_and_post(hunch, evidence, settings, llm_fn)

        print("[4/4] Running deterministic voice and evidence audit...", file=sys.stderr)
    except LLMError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    md_report = render_markdown_report(hunch, queries, evidence, synthesis, provider_label)

    saved_path: Optional[Path] = None
    if not args.no_save:
        if args.output:
            saved_path = Path(args.output)
        else:
            out_dir = REPO_ROOT / settings.get("local_output_dir", "output")
            out_dir.mkdir(parents=True, exist_ok=True)
            saved_path = out_dir / f"{dt.date.today().isoformat()}-{queries['slug']}.md"
        saved_path.parent.mkdir(parents=True, exist_ok=True)
        saved_path.write_text(md_report, encoding="utf-8")

    if args.json:
        print(
            json.dumps(
                {
                    "hunch": hunch,
                    "provider": provider_label,
                    "queries": queries,
                    "brief": synthesis["brief"],
                    "audit": synthesis["audit"],
                    "revisions_used": synthesis["revisions_used"],
                    "saved_to": str(saved_path) if saved_path else None,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print("\n" + md_report)
        if saved_path:
            print(f"Saved report to: {saved_path}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
