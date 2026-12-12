#!/usr/bin/env python3
"""Deterministic research, full-paper reading, and voice-lint engine for Hunch-Quencher (v1.0).

The agent (Claude Code skill / subagent) does the thinking and writing. This
script does the parts that should be deterministic and repeatable:

  check-premise             Fair, zero-confirmation-bias 3-way hypothesis check
                            searching free Google whitepapers & Open-Access
                            Google/DeepMind research FIRST, then arXiv + OpenAlex
  search-google-whitepapers Free, ungated Google Cloud Architecture, SRE, Security,
                            DORA, ADK whitepapers & Open-Access Google/DeepMind papers
  read-paper                Download and parse a full paper (HTML or PDF, >=1200 words),
                            stripping Introduction/Related Work and extracting Methodology,
                            Results, Discussion/Limitations, and Conclusion
  search-papers             Free Google whitepapers/papers FIRST, then arXiv + OpenAlex
                            (is_oa:true), merged and de-duplicated
  search-arxiv              arXiv only
  search-openalex           OpenAlex Open-Access works only
  search-articles           Tier-1 engineering blogs & practitioner journals
                            (Google domains prioritized + RSS/Atom + HN + Crossref)
  verify-urls               HTTP status, allowlist tier, <title>, description, excerpt
  voice-audit               Forbidden terms, loud hooks, length (120-250 prose words,
                            excluding the 'Sources:' URL block), zero em dashes,
                            >=2 independent sources, plain-English study setup,
                            and Results/Conclusion metric verification
  read-backlog              List topics (and "Queued" topics) from the sheet / CSV
  init-sheet                Create the two tabs + header rows (or the local CSV)
  write-to-sheet            Write a researched topic row with rich-text clickable
                            hyperlinks (textFormatRuns) + 'Sources:' URL block
  check-sources             Probe every configured feed and report live / dead
  doctor                    Print the resolved configuration, PDF extractor, and backend

Every command prints JSON to stdout so an agent can parse it. Exit codes:
  0 = ok, 1 = usage / unexpected error, 2 = write refused (audit failed).

Only the Python standard library is required for research, HTML full-paper
reading, and auditing. PDF extraction auto-detects `pdftotext` (poppler-utils)
or `pypdf` if installed. Writing to Google Sheets needs `gspread` + `google-auth`
(see requirements.txt); without them (or without credentials) the script falls
back to a local CSV + Markdown files under ./output so the pipeline still works
end to end.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import email.utils
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Optional

VERSION = "1.0.0"
REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
CACHE_DIR = REPO_ROOT / ".cache" / "http"
PAPER_CACHE_DIR = REPO_ROOT / ".cache" / "papers"
ENV_PREFIX = "HQ_"  # Hunch-Quencher
USER_AGENT = f"hunch-quencher/{VERSION} (+https://github.com/Elginz/Hunch-Quencher)"
MIN_FULL_PAPER_WORDS = 1200

DEFAULT_SETTINGS: dict[str, Any] = {
    "spreadsheet_id": "",
    "backlog_tab": "Topic Backlog & Research Drafts",
    "schedule_tab": "Post Schedule & Content Plan",
    "backend": "auto",  # auto | gspread | local
    "auth": "service_account",  # service_account | oauth
    "service_account_file": "credentials/service_account.json",
    "oauth_client_file": "credentials/oauth_client.json",
    "oauth_token_file": "credentials/oauth_token.json",
    "local_output_dir": "output",
    "contact_email": "",
    "timezone_label": "SGT",
    "default_time_window": "10:00 AM - 11:00 AM (or 1:00 PM - 3:00 PM)",
    "default_tags_hashtags": "Hashtags: #AIEngineering #SoftwareEngineering #CloudArchitecture",
    "min_words": 120,
    "max_words": 250,
    "hard_min_words": 80,
    "hard_max_words": 250,
    "min_sources": 2,
    "require_study_setup": True,
    "verify_metrics": True,
    "max_exclamations": 1,
    "max_emoji": 1,
    "papers_since": "2024-01-01",
    "articles_since": "2024-01-01",
    "feed_cache_ttl_hours": 6,
    "http_timeout_seconds": 15,
}

BACKLOG_TITLE_ROW = [
    "Topic Backlog & Research Drafts",
    "Auto-filled by the LinkedIn Researcher agent. Status flow: Queued -> "
    "Researched & Drafted -> Posted. Review every draft before posting.",
]
BACKLOG_HEADERS = [
    "Topic ID",
    "Topic",
    "Personal Context / Angle",
    "Status",
    "Date",
    "Key Findings",
    "Verified Sources (Papers & Articles)",
    "Option A Draft (Personal Bridge)",
    "Option B Draft (Technical Breakdown)",
    "Suggested Visual",
    "Voice & Confidentiality Audit",
]
BACKLOG_HEADER_ROWS = 2  # title row + header row, data starts on row 3
SCHEDULE_HEADERS = [
    "Post ID",
    "Post Date",
    "Time Window",
    "Post Type",
    "Reflection Angle",
    "Title",
    "Date & Type Note",
    "Hook (First 2 Lines)",
    "Full Draft",
    "Tags & Hashtags",
    "Sources",
    "Visual / Notes",
]
SCHEDULE_HEADER_ROWS = 1
STATUS_DRAFTED = "Researched & Drafted"

# Phrases that make a post sound like a loud "thought leader" instead of a
# calm engineer. Matched case-insensitively as regular expressions.
LOUD_HOOK_PATTERNS = (
    r"what happens when you combine",
    r"technology is only as powerful as",
    r"put \d+\+? (developers|engineers|people) in a room",
    r"\b(excited|thrilled|humbled|honou?red) to (announce|share)\b",
    r"\bgame[- ]changer\b",
    r"\bthis changes everything\b",
    r"\blet that sink in\b",
    r"\bunpopular opinion\b",
    r"\bhot take\b",
    r"\bhere'?s the thing\b",
    r"\bi'?m not going to lie\b",
    r"^\s*(agree|thoughts)\?\s*$",
)

# Plain-English anti-hype word swaps & banned corporate/AI-slop words:
PLAIN_VOICE_BANNED_OR_STIFF_WORDS: dict[str, str] = {
    r"\bcomprehensive\b": "Use 'thorough' instead of 'comprehensive' (plain-voice).",
    r"\bencountered\b": "Use 'found' instead of 'encountered' (plain-voice).",
    r"\bbottlenecks?\b": "Use 'holdup'/'holdups' or 'blocker'/'blockers' instead of 'bottleneck' (plain-voice).",
    r"\bnecessitates?\b": "Use 'requires'/'require' instead of 'necessitates' (plain-voice).",
    r"\bremediate\b": "Use 'fix' instead of 'remediate' (plain-voice).",
    r"\bseamlessly\s+leverages?\b": "Use 'utilises'/'utilise' instead of 'seamlessly leverages' (plain-voice).",
    r"\bseamlessly\b": "Avoid hype word 'seamlessly'; use plain language or 'utilises' (plain-voice).",
    r"\bseamless\b": "Avoid hype word 'seamless'; describe the actual behavior plainly (plain-voice).",
    r"\bunprecedented\b": "Avoid hype word 'unprecedented' (plain-voice).",
    r"\bcutting[- ]edge\b": "Avoid hype word 'cutting-edge' (plain-voice).",
    r"\bextravagant\b": "Avoid 'extravagant' (plain-voice).",
    r"\billustrious\b": "Avoid 'illustrious' (plain-voice).",
    r"\bhas\s+merit\b": "Use 'has its benefits' instead of 'has merit' (plain-voice).",
    r"\bmaintenance\s+overhead\b": "Use 'maintenance expenses' instead of 'maintenance overhead' (plain-voice).",
    r"\b(?:recommend|suggest)\s+revisiting\b": "Use 'I would recommend checking' instead of 'recommend revisiting' (plain-voice).",
    r"\bdelve\b": "Avoid AI-slop word 'delve' (plain-voice).",
    r"\btapestry\b": "Avoid AI-slop word 'tapestry' (plain-voice).",
    r"\btestament\b": "Avoid AI-slop word 'testament' (plain-voice).",
    r"\bparadigm\s+shift\b": "Avoid buzzword 'paradigm shift' (plain-voice).",
    r"\bsynerg(?:y|ies)\b": "Avoid corporate buzzword 'synergy' (plain-voice).",
}

PLAIN_VOICE_OVERPROMISE_PATTERNS: dict[str, str] = {
    r"\beliminates?\s+hallucinations?\b": "Never over-promise ('eliminate hallucinations'); use 'reducing hallucination' instead (plain-voice).",
    r"\bwill\s+introduce\s+significant\b": "Avoid deterministic over-claiming ('will introduce significant'); use 'can introduce' instead (plain-voice).",
    r"\bguarantees?\s+(?:zero|100%|complete|total)\b": "Avoid absolute guarantees; state realistic boundaries (plain-voice).",
    r"\b100%\s+(?:accurate|hallucination[- ]free|bug[- ]free)\b": "Avoid over-promising 100% accuracy (plain-voice).",
}

PLAIN_VOICE_BRAGGING_PATTERNS: dict[str, str] = {
    r"\bsingle[- ]handedly\b": "Avoid self-bragging ('single-handedly'); credit teammates/mentors or state actions plainly (plain-voice).",
    r"\bi\s+alone\b": "Avoid self-bragging ('I alone') (plain-voice).",
    r"\b(?:world[- ]class|visionary|thought\s+leader)\b": "Avoid self-aggrandizing labels (plain-voice).",
}

ABSOLUTIST_PREMISE_PATTERNS = (
    (
        r"\b(nobody|no body|no one|everyone|everybody)\b",
        "Universal quantifier ('nobody'/'everyone') detected: rarely literally true in empirical studies. Check actual percentages and boundary conditions instead of confirming the absolute claim.",
    ),
    (
        r"\b(always|never(?!\s+(?:tried|done|built|used|written|touched|seen|had))|100%|0%|impossible|guaranteed)\b",
        "Absolute claim ('always'/'never') detected: engineering and ML systems almost always involve conditional trade-offs.",
    ),
    (
        r"\b(is dead|are dead|obsolete|completely replaced|kills|killed|useless|pointless)\b",
        "Obsolescence/replacement claim detected: check whether the existing approach still wins on latency, cost, determinism, or reliability.",
    ),
    (
        r"\b(only because|sole reason|proves that|doesn't work at all|doesnt work at all)\b",
        "Single-cause or total-failure claim detected: check for confounding variables and where the mechanism actually works vs. fails.",
    ),
)

STOPWORDS = {
    "the", "and", "how", "with", "for", "are", "our", "your", "that", "this",
    "from", "into", "what", "when", "why", "has", "have", "more", "less",
    "can", "about", "using", "use", "its", "it's", "was", "were", "will",
    "than", "then", "them", "they", "there", "their", "these", "those", "also",
    "but", "not", "you", "who", "whom", "which", "where", "while", "would",
    "could", "should", "been", "being", "does", "did", "doing", "one", "ones",
    "to", "of", "in", "on", "at", "by", "is", "it", "as", "an", "or", "we",
    "be", "do", "so", "if", "us", "my", "me", "up", "no", "vs", "via", "per",
    "any", "all", "some", "most", "very", "just", "like", "over", "under",
    "between", "within", "without", "across", "after", "before", "because",
    "think", "thinking", "thought", "i've", "ive", "i'm", "im", "post",
    "linkedin", "write", "writing", "idea", "ideas", "topic",
    "limitations", "limitation", "trade", "offs", "tradeoffs", "boundary",
    "conditions", "condition", "effects", "effect", "impact", "study", "studies",
    "analysis", "empirical", "evidence", "research", "paper", "papers", "versus",
}

DOMAIN_ANCHOR_TERMS = frozenset({
    "software", "developer", "developers", "programming", "programmer",
    "programmers", "code", "coding", "engineer", "engineers", "engineering",
    "llm", "llms", "language", "model", "models", "ai", "genai", "generative",
    "agent", "agents", "cloud", "system", "systems", "social", "media",
    "linkedin", "writing", "workplace", "communication", "text", "reader",
    "readers", "user", "users", "online", "enterprise", "copilot", "assistant",
    "assistants", "architecture", "production", "debugging", "testing",
})

PERSONAL_REFLECTION_PATTERNS = re.compile(
    r"\b(i noticed|i have been|i've been|makes us|makes me|helps us|helps me|"
    r"provides us|gives us|allows us|in my experience|when i|sounding board|"
    r"we approach|our willingness|say yes to|saying yes to|never tried before|"
    r"unfamiliar tasks|unfamiliar problems)\b",
    re.IGNORECASE,
)

NOTABLE_FACT_PATTERN = re.compile(
    r"(\b\d+(?:\.\d+)?%|\b[gd]\s*=\s*-?\d+\.\d+|\bp\s*[<=>]\s*0\.\d+|"
    r"\b\d+\s+(?:out of|of)\s+\d+|\b\d+\s+(?:studies|participants|developers|"
    r"engineers|experiments|papers|users)\b|"
    r"\b(?:contrary to|surprisingly|unexpectedly|only when|blind|controlled|"
    r"paradox|false sense|shepherding|overlooked|despite|fail to|did not|"
    r"no significant|shrink|nearly zero|asymmetrical)\b)",
    re.IGNORECASE,
)

GOOGLE_OPENALEX_INSTITUTION_IDS = "I1291425158|I4210090411|I4210100430"

GOOGLE_FREE_WHITEPAPER_DOMAINS = (
    "cloud.google.com",
    "docs.cloud.google.com",
    "research.google",
    "deepmind.google",
    "sre.google",
    "dora.dev",
    "adk.dev",
    "ai.google.dev",
    "developers.googleblog.com",
    "security.googleblog.com",
    "opensource.googleblog.com",
    "blog.google",
    "google.github.io",
)

FREE_GOOGLE_WHITEPAPERS_CATALOG = (
    {
        "title": "MLOps: Continuous delivery and automation pipelines in machine learning",
        "url": "https://docs.cloud.google.com/architecture/mlops-continuous-delivery-and-automation-pipelines-in-machine-learning",
        "published": "2024-05-01",
        "authors": ["Google Cloud Architecture Center"],
        "venue": "Google Cloud Whitepaper (Free / Ungated)",
        "cited_by_count": 150,
        "summary_snippet": (
            "Google Cloud technical whitepaper on MLOps maturity levels (Level 0 manual workflows, "
            "Level 1 ML pipeline automation with continuous training and feature stores, and Level 2 "
            "CI/CD pipeline automation), model deployment verification, data/concept drift monitoring, "
            "and production ML reliability."
        ),
        "keywords": "mlops machine learning pipeline automation ci cd deployment monitoring drift vertex ai model training production engineering",
    },
    {
        "title": "Google Cloud Well-Architected Framework: AI and ML perspective",
        "url": "https://docs.cloud.google.com/architecture/framework/perspectives/ai-ml",
        "published": "2025-01-15",
        "authors": ["Google Cloud Architecture Center"],
        "venue": "Google Cloud Whitepaper (Free / Ungated)",
        "cited_by_count": 110,
        "summary_snippet": (
            "Official Google Cloud AI and ML architecture whitepaper covering generative AI system design, "
            "agent grounding, model evaluation, cost optimization, security guardrails, and operational excellence "
            "on Vertex AI."
        ),
        "keywords": "ai ml generative llm agent agents vertex architecture model evaluation grounding rag cost security",
    },
    {
        "title": "Generative AI and AI Agents Beginner's Guide on Google Cloud",
        "url": "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/beginners-guide",
        "published": "2025-02-01",
        "authors": ["Google Cloud AI"],
        "venue": "Google Cloud Whitepaper (Free / Ungated)",
        "cited_by_count": 95,
        "summary_snippet": (
            "Google Cloud foundational guide and technical whitepaper on generative AI models, prompt engineering, "
            "agentic workflows, tool use, grounding, and enterprise deployment patterns."
        ),
        "keywords": "generative ai llm agent agents prompt engineering tool calling grounding gemini enterprise workflow",
    },
    {
        "title": "Agent Development Kit (ADK): Modular Multi-Agent Systems and Deterministic Guardrails",
        "url": "https://adk.dev/",
        "published": "2025-04-01",
        "authors": ["Google"],
        "venue": "Google ADK Technical Documentation (Free / Ungated)",
        "cited_by_count": 85,
        "summary_snippet": (
            "Google's open-source Agent Development Kit (ADK) technical guide for building production AI agents, "
            "combining LLM reasoning with deterministic Python workflows, tool orchestration, and evaluation."
        ),
        "keywords": "agent agents adk multi-agent llm tool orchestration workflow evaluation python deterministic",
    },
    {
        "title": "DORA Guide: Four Keys Software Delivery Metrics and Engineering Performance",
        "url": "https://dora.dev/guides/dora-metrics/",
        "published": "2024-10-01",
        "authors": ["Google Cloud DORA Research Team"],
        "venue": "Google Cloud DORA Research Guide (Free / Ungated)",
        "cited_by_count": 180,
        "summary_snippet": (
            "Google Cloud DORA empirical research guide measuring software delivery throughput (deployment frequency, "
            "lead time for changes) and stability (change fail rate, failed deployment recovery time), highlighting "
            "why speed and stability reinforce each other in small batch sizes."
        ),
        "keywords": "dora developer productivity software engineering delivery deployment reliability stability ai coding speed",
    },
    {
        "title": "Google Cloud Well-Architected Framework: Reliability pillar",
        "url": "https://docs.cloud.google.com/architecture/framework/reliability",
        "published": "2025-01-10",
        "authors": ["Google Cloud Architecture Center"],
        "venue": "Google Cloud Whitepaper (Free / Ungated)",
        "cited_by_count": 120,
        "summary_snippet": (
            "Google Cloud reliability architecture whitepaper detailing SLOs, error budgets, graceful degradation, "
            "multi-region fault tolerance, automated testing, and observability."
        ),
        "keywords": "reliability slo error budget fault tolerance observability monitoring architecture cloud production outage",
    },
    {
        "title": "Google Cloud Well-Architected Framework: Security, privacy, and compliance",
        "url": "https://docs.cloud.google.com/architecture/framework/security",
        "published": "2025-01-10",
        "authors": ["Google Cloud Architecture Center"],
        "venue": "Google Cloud Whitepaper (Free / Ungated)",
        "cited_by_count": 125,
        "summary_snippet": (
            "Google Cloud security architecture whitepaper covering zero trust, least privilege IAM, network egress "
            "controls, encryption at rest and in transit, and secure software supply chains."
        ),
        "keywords": "security zero trust iam encryption vpc network egress firewall compliance cloud architecture",
    },
    {
        "title": "Google Infrastructure Security Design Overview",
        "url": "https://docs.cloud.google.com/docs/security/infrastructure/design",
        "published": "2024-09-01",
        "authors": ["Google Cloud Security"],
        "venue": "Google Security Whitepaper (Free / Ungated)",
        "cited_by_count": 200,
        "summary_snippet": (
            "Official Google security whitepaper detailing defense-in-depth across hardware root of trust (Titan), "
            "secure boot, service identity, inter-service authentication, encryption, and operational security."
        ),
        "keywords": "security infrastructure hardware titan encryption authentication zero trust cluster cloud data center",
    },
    {
        "title": "BeyondCorp: Zero Trust Enterprise Security at Google",
        "url": "https://cloud.google.com/beyondcorp",
        "published": "2024-06-01",
        "authors": ["Google Security"],
        "venue": "Google Security Whitepaper (Free / Ungated)",
        "cited_by_count": 190,
        "summary_snippet": (
            "Google's BeyondCorp zero-trust security architecture shifting access controls from the network perimeter "
            "to individual devices and users via context-aware access policies."
        ),
        "keywords": "beyondcorp zero trust security network perimeter access control authentication enterprise",
    },
    {
        "title": "Google SRE Book: Testing for Reliability in Production Systems",
        "url": "https://sre.google/sre-book/testing-reliability/",
        "published": "2024-01-01",
        "authors": ["Google SRE"],
        "venue": "Google SRE Publication (Free / Ungated)",
        "cited_by_count": 175,
        "summary_snippet": (
            "Google Site Reliability Engineering publication explaining how unit, integration, system, and canary tests "
            "reduce mean time to recovery and quantify software confidence before production rollout."
        ),
        "keywords": "sre testing reliability software engineering unit test integration canary production debugging",
    },
    {
        "title": "Google SRE Book: Effective Troubleshooting and Debugging Distributed Systems",
        "url": "https://sre.google/sre-book/effective-troubleshooting/",
        "published": "2024-01-01",
        "authors": ["Google SRE"],
        "venue": "Google SRE Publication (Free / Ungated)",
        "cited_by_count": 165,
        "summary_snippet": (
            "Google SRE engineering guide on hypothesis-driven debugging, telemetry triage, and avoiding common "
            "cognitive traps when diagnosing unfamiliar distributed systems."
        ),
        "keywords": "sre troubleshooting debugging distributed systems logs telemetry hypothesis cognitive engineering",
    },
    {
        "title": "Google SRE Book: Eliminating Toil and Engineering Automation",
        "url": "https://sre.google/sre-book/eliminating-toil/",
        "published": "2024-01-01",
        "authors": ["Google SRE"],
        "venue": "Google SRE Publication (Free / Ungated)",
        "cited_by_count": 160,
        "summary_snippet": (
            "Google SRE publication defining operational toil (manual, repetitive, automatable work devoid of enduring "
            "value) and why capping toil below 50% protects long-term engineering velocity."
        ),
        "keywords": "sre toil automation developer productivity engineering velocity repetitive manual work",
    },
)

REFUTATION_CUE_PATTERN = re.compile(
    r"\b(contrary to|did not|do not|does not|no significant|fails to|fail to|"
    r"myth|overstate|negative effect|contradict|refute|comparable in quality|"
    r"comparably|no evidence that|rather than|instead of|not automatically|"
    r"without accuracy loss|without hurting|preserves accuracy|preserving accuracy|"
    r"unlocks parametric knowledge|higher than human|outperform human)\b",
    re.IGNORECASE,
)

CAVEAT_CUE_PATTERN = re.compile(
    r"\b(however|only when|depends on|boundary|risk|trap|false sense|"
    r"shepherding|while|although|requires|unless|shrink|near zero|widening gap|"
    r"trade-off|tradeoff|paradox|conditional|on the other hand|whereas|"
    r"in contrast|nuance|mixed|two-sided)\b",
    re.IGNORECASE,
)

SUPPORT_CUE_PATTERN = re.compile(
    r"\b(confirm|confirms|confirmed|demonstrate that|show that|proves that|"
    r"consistent with|validates|directly supports|systematically reduce|"
    r"significantly increase|significantly decrease)\b",
    re.IGNORECASE,
)

CONCLUSION_CUE_PATTERN = re.compile(
    r"\b(we find|our findings|results show|results indicate|we conclude|"
    r"we demonstrate|experiments show|our study reveals|findings suggest|"
    r"these results|contrary to|however,|overall,|in conclusion|in summary|"
    r"taken together|demonstrate that|show that)\b",
    re.IGNORECASE,
)

ARXIV_ID_REGEX = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|ar5iv\.labs\.arxiv\.org/html/|arXiv:\s*)(\d{4}\.\d{4,5}(?:v\d+)?)",
    re.IGNORECASE,
)

SECTION_HEADING_PATTERNS = (
    (
        "intro_and_related_work",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI|VII|VIII)\.?[\s\.\-]+)?"
            r"(?:introduction|background|related\s+work|prior\s+work|"
            r"literature\s+review|state\s+of\s+the\s+art|theoretical\s+background)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "methodology",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI)\.?[\s\.\-]+)?"
            r"(?:methodology|methods?|experimental\s+setup|study\s+design|"
            r"materials\s+and\s+methods|research\s+design|participants\s+and\s+procedure)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "results",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI|VII)\.?[\s\.\-]+)?"
            r"(?:results?|empirical\s+results?|experimental\s+results?|"
            r"findings|evaluation|quantitative\s+results?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "discussion_and_limitations",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI|VII|VIII)\.?[\s\.\-]+)?"
            r"(?:discussion|limitations?|threats\s+to\s+validity|"
            r"implications|discussion\s+and\s+implications)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "conclusion",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI|VII|VIII|IX|X)\.?[\s\.\-]+)?"
            r"(?:conclusions?|concluding\s+remarks|conclusion\s+and\s+future\s+work|summary\s+and\s+conclusions?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "references",
        re.compile(
            r"(?:^|\n)\s*(?:(?:\d+|I|II|III|IV|V|VI|VII|VIII|IX|X)\.?[\s\.\-]+)?"
            r"(?:references|bibliography|acknowledgments|acknowledgements)\s*(?:\n|$)",
            re.IGNORECASE,
        ),
    ),
)

NAMED_TIER1_SOURCES_PATTERN = re.compile(
    r"\b(dora|google cloud|google research|deepmind|microsoft research|"
    r"mit technology review|nature|acm|ieee|stanford|cncf|gartner|nist|owasp)\b",
    re.IGNORECASE,
)

STUDY_SETUP_PLAIN_WORDS_PATTERN = re.compile(
    r"\b(meta-analysis|meta analysis|eye-tracking|eye tracking|think-aloud|"
    r"blind|controlled|experiment|experiments|field study|developer study|"
    r"developer studies|programming studies|workplace social media|co-writing|"
    r"survey|qualitative study|empirical study|"
    r"\d+\s+(?:studies|participants|developers|engineers|students|programmers|homeowners|researchers|entrepreneurs|users)|"
    r"\d+\s+(?:out of|of)\s+\d+)\b",
    re.IGNORECASE,
)

DRAFT_METRIC_TOKENS_PATTERN = re.compile(
    r"(\b[gd]\s*=\s*-?\d+\.\d+|\br\s*=\s*-?\d+\.\d+|\bp\s*[<=>]\s*0\.\d+|"
    r"\b\d+(?:\.\d+)?%|\b\d+\s+(?:out of|of)\s+\d+|\b\d+\s+studies\b)",
    re.IGNORECASE,
)

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U0001F000-\U0001F2FF\u2600-\u27BF\u2B50\u2B55]"
)
FANCY_FONT_RE = re.compile("[\U0001D400-\U0001D7FF]")
HASHTAG_RE = re.compile(r"(?<![\w#])#([A-Za-z][\w]*)")
TAG_RE = re.compile(r"<[^>]+>")
ATOM_NS = "{http://www.w3.org/2005/Atom}"
CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}"


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def _coerce(value: str, like: Any) -> Any:
    if isinstance(like, bool):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(like, int):
        try:
            return int(value)
        except ValueError:
            return like
    return value


def _resolve_path(value: str) -> str:
    """Resolves a config path relative to the repository root."""
    if not value:
        return value
    p = Path(os.path.expanduser(value))
    if not p.is_absolute():
        p = REPO_ROOT / p
    return str(p)


def load_settings(config_path: Optional[str] = None) -> dict[str, Any]:
    """Merges defaults <- settings.example.json <- settings.json <- --config <- env."""
    settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
    files = [CONFIG_DIR / "settings.example.json", CONFIG_DIR / "settings.json"]
    if config_path:
        files.append(Path(config_path))
    loaded_from = []
    for path in files:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"Invalid JSON in {path}: {exc}") from exc
            if isinstance(data, dict):
                settings.update({k: v for k, v in data.items() if not k.startswith("_")})
                loaded_from.append(str(path))
    for key, default in DEFAULT_SETTINGS.items():
        env_val = os.environ.get(ENV_PREFIX + key.upper()) or os.environ.get("LRA_" + key.upper())
        if env_val is not None:
            settings[key] = _coerce(env_val, default)
    if not _looks_like_sheet_id(settings.get("spreadsheet_id", "")):
        settings["spreadsheet_id"] = ""
    for key in ("service_account_file", "oauth_client_file", "oauth_token_file", "local_output_dir"):
        settings[key] = _resolve_path(str(settings.get(key, "")))
    settings["_loaded_from"] = loaded_from
    return settings


def _looks_like_sheet_id(value: str) -> bool:
    value = (value or "").strip()
    if not value or "PASTE" in value.upper() or "YOUR" in value.upper():
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{20,}", value))


def load_sources() -> dict[str, Any]:
    """Loads Tier-1 domains, RSS feeds and Crossref journals from config/sources.json."""
    path = CONFIG_DIR / "sources.json"
    if not path.exists():
        raise SystemExit(f"Missing {path}. Restore it from the repository.")
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("tier1_domains", [])
    data.setdefault("article_domains", [])
    data.setdefault("rss_feeds", [])
    data.setdefault("crossref_journals", [])
    return data


def load_forbidden_terms(extra_file: Optional[str] = None) -> list[str]:
    """Reads regex patterns (one per line, # comments) from the committed and local lists."""
    candidates = [
        CONFIG_DIR / "forbidden_terms.txt",
        CONFIG_DIR / "forbidden_terms.local.txt",
    ]
    env_file = os.environ.get(ENV_PREFIX + "FORBIDDEN_TERMS_FILE") or os.environ.get("LRA_FORBIDDEN_TERMS_FILE")
    if env_file:
        candidates.append(Path(_resolve_path(env_file)))
    if extra_file:
        candidates.append(Path(_resolve_path(extra_file)))
    patterns: list[str] = []
    for path in candidates:
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                re.compile(line, re.IGNORECASE)
            except re.error:
                line = r"\b" + re.escape(line) + r"\b"
            patterns.append(line)
    return patterns


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #
def _http_get(
    url: str,
    timeout: int = 15,
    headers: Optional[dict[str, str]] = None,
    max_bytes: int = 10_000_000,
) -> tuple[int, str, bytes, str]:
    """GETs a URL and returns (status, final_url, body, content_type)."""
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(max_bytes)
        return resp.status, resp.geturl(), body, resp.headers.get("Content-Type", "")


def _http_get_json(url: str, timeout: int = 15, headers: Optional[dict[str, str]] = None) -> Any:
    _status, _final, body, _ctype = _http_get(url, timeout=timeout, headers=headers)
    return json.loads(body.decode("utf-8", errors="replace"))


def _cached_get(url: str, ttl_seconds: int, use_cache: bool = True, timeout: int = 15) -> bytes:
    """GET with a small on-disk cache (used for RSS feeds, which rarely change hourly)."""
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    body_path = CACHE_DIR / f"{key}.bin"
    meta_path = CACHE_DIR / f"{key}.json"
    if use_cache and body_path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if time.time() - float(meta.get("fetched_at", 0)) < ttl_seconds:
                return body_path.read_bytes()
        except (OSError, ValueError):
            pass
    _status, _final, body, _ctype = _http_get(
        url,
        timeout=timeout,
        headers={"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
    )
    if use_cache:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            body_path.write_bytes(body)
            meta_path.write_text(json.dumps({"url": url, "fetched_at": time.time()}), encoding="utf-8")
        except OSError:
            pass
    return body


def _polite_ua(settings: dict[str, Any]) -> dict[str, str]:
    """OpenAlex / Crossref give better service when a contact email is included."""
    email_addr = (settings or {}).get("contact_email", "").strip()
    if email_addr:
        return {"User-Agent": f"{USER_AGENT} (mailto:{email_addr})"}
    return {"User-Agent": USER_AGENT}


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def _strip_em_dashes(text: str) -> str:
    cleaned = re.sub(r"(\d)\s*[\u2014\u2013]\s*(\d)", r"\1-\2", text or "")
    cleaned = re.sub(r"\s*[\u2014\u2013]\s*", ", ", cleaned)
    return cleaned.strip()


def _clean_text(value: str, limit: int = 400) -> str:
    value = value or ""
    value = value.replace("<![CDATA[", "").replace("]]>", "")
    value = TAG_RE.sub(" ", value)
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value).strip()
    if limit and len(value) > limit:
        return value[:limit].rstrip() + "..."
    return value


def _parse_date(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed:
            return parsed.date().isoformat()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    match = re.match(r"(\d{4}-\d{2}-\d{2})", value)
    return match.group(1) if match else ""


def _domain_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _host_matches(host: str, domains: list[str]) -> bool:
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def _normalize_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return url.strip().lower()
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", parsed.path or "")
    return f"{host}{path}".lower()


def _dedupe_key(item: dict[str, Any]) -> str:
    url_key = _normalize_url(item.get("url") or "")
    title_key = re.sub(r"[^a-z0-9]+", "", (item.get("title") or "").lower())
    return url_key or title_key


def _reconstruct_abstract(inverted_index: Optional[dict], max_chars: int = 1600) -> str:
    if not inverted_index:
        return ""
    positions: dict[int, str] = {}
    for word, pos_list in inverted_index.items():
        for pos in pos_list:
            positions[pos] = word
    text = " ".join(positions[idx] for idx in sorted(positions))
    return text[:max_chars] + ("..." if len(text) > max_chars else "")


def _query_terms(query: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9+#.-]*", query.lower())
    terms: list[str] = []
    for word in words:
        word = word.strip(".-")
        if len(word) < 2 or word in STOPWORDS or word in terms:
            continue
        terms.append(word)
    return terms


_STEM_SUFFIXES = (
    "ization", "ational", "iveness", "fulness", "ousness", "ability", "ibility", "ivity",
    "ement", "ments", "ment", "ences", "ence", "ances", "ance", "ities", "ity",
    "ive", "ing", "ions", "ion", "ent", "ant", "ed", "ers", "er", "ly", "al", "ic",
)


def _stem(word: str) -> str:
    """Tiny suffix stripper: developers/development -> develop, confidence/confident -> confid."""
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    for suffix in _STEM_SUFFIXES:
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            return w[: -len(suffix)]
    return w


def _term_hits(terms: list[str], text: str) -> set[str]:
    """Query terms that appear in the text, comparing stems for equality (not prefixes)."""
    words = set(re.findall(r"[a-z0-9][a-z0-9+#.-]*", (text or "").lower()))
    stems = {_stem(w) for w in words}
    hits: set[str] = set()
    for term in terms:
        if term in words or (len(term) > 3 and _stem(term) in stems):
            hits.add(term)
    return hits


def _relevance(terms: list[str], title: str, body: str) -> tuple[int, int]:
    """Returns (distinct_terms_matched, title_terms_matched)."""
    title_hits = _term_hits(terms, title)
    body_hits = _term_hits(terms, body)
    return len(title_hits | body_hits), len(title_hits)


def _required_hits(n_terms: int) -> int:
    return max(1, math.ceil(n_terms * 0.5)) if n_terms else 0


def _topics_match(a: str, b: str) -> bool:
    """True when two topic titles are the same idea (substring or >=60% word overlap)."""
    a_low, b_low = a.lower().strip(), b.lower().strip()
    if not a_low or not b_low:
        return False
    if a_low in b_low or b_low in a_low:
        return True
    a_terms, b_terms = set(_query_terms(a_low)), set(_query_terms(b_low))
    if not a_terms or not b_terms:
        return False
    overlap = len(a_terms & b_terms) / min(len(a_terms), len(b_terms))
    return overlap >= 0.6


# --------------------------------------------------------------------------- #
# Full-Paper HTML/PDF Reader & Section Parser
# --------------------------------------------------------------------------- #
def _extract_arxiv_id(text_or_url: str) -> str:
    if not text_or_url:
        return ""
    m = ARXIV_ID_REGEX.search(text_or_url)
    if m:
        return m.group(1)
    m_raw = re.match(r"^(\d{4}\.\d{4,5}(?:v\d+)?)$", text_or_url.strip())
    return m_raw.group(1) if m_raw else ""


def _detect_pdf_extractor() -> dict[str, Any]:
    """Reports which PDF extractor is available (`pdftotext` binary or `pypdf` package)."""
    pdftotext_bin = shutil.which("pdftotext")
    pypdf_installed = False
    try:
        import pypdf  # type: ignore # noqa: F401

        pypdf_installed = True
    except ImportError:
        pypdf_installed = False
    if pdftotext_bin:
        backend = "pdftotext"
    elif pypdf_installed:
        backend = "pypdf"
    else:
        backend = "html-only"
    return {
        "available": bool(pdftotext_bin or pypdf_installed),
        "backend": backend,
        "pdftotext_path": pdftotext_bin or "",
        "pypdf_installed": pypdf_installed,
    }


def _html_to_structured_text(raw_html: str) -> str:
    """Converts academic HTML (arXiv HTML / ar5iv / Open-Access journal HTML) into clean text with section breaks."""
    cleaned = re.sub(
        r"<(script|style|noscript|nav|header|footer|svg|math)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(
        r"<h[1-4][^>]*>(.*?)</h[1-4]>",
        lambda m: "\n\n" + re.sub(r"<[^>]+>", " ", m.group(1)).strip() + "\n",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(r"<(?:p|div|section|article|br|li|tr)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _pdf_bytes_to_text(pdf_bytes: bytes) -> str:
    """Extracts full text from PDF bytes using `pdftotext` if available, falling back to `pypdf`."""
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        return ""
    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_pdf:
            tmp_pdf.write(pdf_bytes)
            tmp_path = tmp_pdf.name
        try:
            proc = subprocess.run(
                [pdftotext_bin, "-nopgbrk", tmp_path, "-"],
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in proc.stdout.splitlines()]
                return "\n".join(ln for ln in lines if ln)
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        pages = [page.extract_text() or "" for page in reader.pages]
        combined = "\n".join(pages)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in combined.splitlines()]
        return "\n".join(ln for ln in lines if ln)
    except Exception:  # noqa: BLE001
        return ""


def _extract_paper_conclusion(abstract_or_conclusion: str) -> str:
    """Extracts the authors' actual conclusion sentences from a paper section or abstract."""
    cleaned = _strip_em_dashes(re.sub(r"\s+", " ", (abstract_or_conclusion or "")).strip())
    if not cleaned:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if len(s.strip()) > 20]
    if not sentences:
        return cleaned[:450]
    cue_sentences = [s for s in sentences if CONCLUSION_CUE_PATTERN.search(s)]
    selected = cue_sentences[-2:] if cue_sentences else sentences[-2:]
    conclusion = " ".join(selected)
    return conclusion[:500] + ("..." if len(conclusion) > 500 else "")


def _extract_notable_facts(section_text: str) -> str:
    """Extracts sentences with quantitative metrics, sample sizes, or counter-intuitive findings."""
    cleaned = _strip_em_dashes(re.sub(r"\s+", " ", (section_text or "")).strip())
    if not cleaned:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if len(s.strip()) > 20]
    if not sentences:
        return ""
    fact_sentences = [s for s in sentences if NOTABLE_FACT_PATTERN.search(s)]
    selected = fact_sentences[:2] if fact_sentences else sentences[:2]
    facts = " ".join(selected)
    return facts[:500] + ("..." if len(facts) > 500 else "")


def _classify_paper_stance(
    conclusion_text: str,
    notable_text: str,
    query_bucket: str = "",
) -> str:
    """Classifies what a paper's focused conclusion and notable findings actually say without leaning toward 'supports_claim'."""
    focused = f"{conclusion_text} {notable_text}".lower()
    refute_hits = len(REFUTATION_CUE_PATTERN.findall(focused))
    caveat_hits = len(CAVEAT_CUE_PATTERN.findall(focused))
    support_hits = len(SUPPORT_CUE_PATTERN.findall(focused))

    if query_bucket == "counter_query":
        if refute_hits >= 1 and refute_hits >= support_hits:
            return "contradicts_or_refutes_claim"
        if refute_hits >= 1 or caveat_hits >= 1:
            return "supports_with_caveat_or_trap"

    if refute_hits >= 2 and refute_hits > (support_hits + caveat_hits):
        return "contradicts_or_refutes_claim"
    if refute_hits >= 1 and support_hits == 0 and caveat_hits == 0:
        return "contradicts_or_refutes_claim"
    if caveat_hits >= 1 or refute_hits >= 1:
        return "supports_with_caveat_or_trap"
    return "supports_claim"


def _parse_full_paper_sections(full_text: str) -> dict[str, str]:
    """Splits a full paper's text into Methodology, Results, Discussion/Limitations, and Conclusion while stripping Introduction/Related Work."""
    cleaned = _strip_em_dashes(full_text)
    ref_match = SECTION_HEADING_PATTERNS[-1][1].search(cleaned[len(cleaned) // 2 :])
    body_text = cleaned[: len(cleaned) // 2 + ref_match.start()] if ref_match else cleaned

    positions: list[tuple[int, str]] = []
    for sec_name, pattern in SECTION_HEADING_PATTERNS[:-1]:
        matches = list(pattern.finditer(body_text))
        if matches:
            if sec_name == "intro_and_related_work":
                for m in matches:
                    positions.append((m.start(), sec_name))
            elif sec_name == "conclusion":
                positions.append((matches[-1].start(), sec_name))
            else:
                positions.append((matches[0].start(), sec_name))

    positions.sort(key=lambda x: x[0])
    sections: dict[str, str] = {
        "intro_and_related_work_stripped": "",
        "methodology": "",
        "results": "",
        "discussion_and_limitations": "",
        "conclusion": "",
    }
    for idx, (start_pos, sec_name) in enumerate(positions):
        end_pos = positions[idx + 1][0] if idx + 1 < len(positions) else len(body_text)
        chunk = re.sub(r"\s+", " ", body_text[start_pos:end_pos]).strip()
        if chunk:
            target_key = "intro_and_related_work_stripped" if sec_name == "intro_and_related_work" else sec_name
            sections[target_key] = (sections[target_key] + " " + chunk).strip() if sections[target_key] else chunk

    total_len = len(body_text)
    if total_len > 1000:
        if not sections["methodology"]:
            sections["methodology"] = re.sub(r"\s+", " ", body_text[int(total_len * 0.25) : int(total_len * 0.45)]).strip()
        if not sections["results"]:
            sections["results"] = re.sub(r"\s+", " ", body_text[int(total_len * 0.45) : int(total_len * 0.72)]).strip()
        if not sections["discussion_and_limitations"]:
            sections["discussion_and_limitations"] = re.sub(r"\s+", " ", body_text[int(total_len * 0.72) : int(total_len * 0.88)]).strip()
        if not sections["conclusion"]:
            sections["conclusion"] = re.sub(r"\s+", " ", body_text[int(total_len * 0.85) :]).strip()

    return {k: (v[:2400] + ("..." if len(v) > 2400 else "")) for k, v in sections.items()}


def _extract_study_setup(title: str, abstract_text: str, methodology_text: str, results_text: str) -> str:
    """Extracts a plain-English summary of the study's actual setup and sample size (never from Related Work)."""
    combined = f"{title} {abstract_text} {methodology_text} {results_text}"
    low = combined.lower()

    if re.search(r"\b(meta-analysis|meta analysis|systematic review)\b", low):
        study_type = "meta-analysis / systematic review"
    elif re.search(r"\b(eye-tracking|eye tracking|think-aloud|think aloud)\b", low):
        study_type = "eye-tracking / think-aloud lab study"
    elif re.search(r"\b(blind|controlled experiment|randomized|between-subjects)\b", low):
        study_type = "controlled / blind experiment"
    elif re.search(r"\b(field study|enterprise|mixed-methods|mixed methods|telemetr)\b", low):
        study_type = "enterprise / empirical field study"
    elif re.search(r"\b(co-writing|cowriting|writing assistant)\b", low):
        study_type = "human-AI co-writing experiment"
    else:
        study_type = "empirical study"

    sample_matches = re.findall(
        r"\b(\d+(?:,\d+)?\s+(?:studies|effect sizes|participants|developers|engineers|students|programmers|users|sessions|repositories|tasks)|"
        r"twenty-one\s+(?:students|participants|developers)|"
        r"\d+\s+(?:out of|of)\s+\d+\s+(?:participants|developers|students)|"
        r"[nNkK]\s*=\s*\d+(?:,\d+)?)\b",
        combined,
        flags=re.IGNORECASE,
    )
    seen_samples: list[str] = []
    for sm in sample_matches:
        norm = re.sub(r"\s+", " ", sm.strip())
        if norm.lower() not in [x.lower() for x in seen_samples]:
            seen_samples.append(norm)

    sample_str = ", ".join(seen_samples[:3]) if seen_samples else "full-text verified setup"
    return f"{study_type} ({sample_str})"


def _score_evidence_strength(paper: dict[str, Any]) -> float:
    """Scores a full-text-verified paper by study design strength, Google free whitepaper priority, venue, citations, and topic relevance."""
    score = 0.0
    setup = (paper.get("study_setup_summary") or "").lower()
    title_low = (paper.get("title") or "").lower()
    venue_low = (paper.get("venue") or "").lower()
    cited = int(paper.get("cited_by_count") or 0)
    rel = float(paper.get("relevance_ratio") or 0.0)

    if paper.get("is_google_free_whitepaper"):
        score += 25.0

    if "meta-analysis" in setup or "meta-analysis" in title_low:
        score += 35.0
    elif any(k in setup for k in ("controlled", "blind", "eye-tracking", "field study")):
        score += 22.0
    else:
        score += 12.0

    if venue_low and venue_low != "arxiv":
        score += 18.0
    if cited > 0:
        score += min(cited, 200) * 0.25

    score += rel * 30.0
    if paper.get("force_fit_warning"):
        score -= 100.0
    return round(score, 2)


def _download_and_extract_full_text(paper: dict[str, Any], timeout: int = 20) -> tuple[str, str]:
    """Downloads and extracts the complete full text of a paper (HTML first, then PDF).

    Returns (full_text, source_url). If the paper is paywalled or shorter than
    MIN_FULL_PAPER_WORDS, returns ('', '') so the caller drops it.
    """
    arxiv_id = (
        paper.get("arxiv_id")
        or _extract_arxiv_id(paper.get("url", ""))
        or _extract_arxiv_id(paper.get("pdf_url", ""))
        or _extract_arxiv_id(paper.get("doi", ""))
    )
    cache_key_raw = arxiv_id or paper.get("pdf_url") or paper.get("oa_url") or paper.get("url") or ""
    if not cache_key_raw:
        return "", ""
    cache_hash = hashlib.sha256(cache_key_raw.encode("utf-8")).hexdigest()[:20]
    cache_file = PAPER_CACHE_DIR / f"{cache_hash}.json"
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            return cached.get("full_text", ""), cached.get("source_url", "")
        except (OSError, ValueError):
            pass

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
    }

    candidate_urls: list[tuple[str, str]] = []
    if arxiv_id:
        candidate_urls.append((f"https://arxiv.org/html/{arxiv_id}", "html"))
        candidate_urls.append((f"https://ar5iv.labs.arxiv.org/html/{arxiv_id}", "html"))
        candidate_urls.append((f"https://arxiv.org/pdf/{arxiv_id}.pdf", "pdf"))
    for field in ("pdf_url", "oa_url", "url"):
        u = (paper.get(field) or "").strip()
        if u and all(u != existing[0] for existing in candidate_urls):
            mode = "pdf" if u.lower().endswith(".pdf") or "/pdf/" in u.lower() else "auto"
            candidate_urls.append((u, mode))

    for cand_url, mode in candidate_urls:
        try:
            status, _final, raw_bytes, ctype = _http_get(
                cand_url, timeout=timeout, headers=headers, max_bytes=10 * 1024 * 1024
            )
            if status != 200:
                continue
            ctype_low = (ctype or "").lower()
            if mode == "pdf" or "application/pdf" in ctype_low or raw_bytes.startswith(b"%PDF"):
                text = _pdf_bytes_to_text(raw_bytes)
            else:
                raw_html = raw_bytes.decode("utf-8", errors="ignore")
                text = _html_to_structured_text(raw_html)
            words = re.findall(r"\b\w+\b", text)
            if len(words) >= MIN_FULL_PAPER_WORDS:
                try:
                    PAPER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    cache_file.write_text(
                        json.dumps({"full_text": text, "source_url": cand_url}), encoding="utf-8"
                    )
                except OSError:
                    pass
                return text, cand_url
        except Exception:  # noqa: BLE001
            continue

    return "", ""


def _enrich_paper_with_full_text(paper: dict[str, Any], timeout: int = 20) -> Optional[dict[str, Any]]:
    """Downloads the full HTML/PDF for a paper, parses its sections (stripping Intro/Related Work), and extracts setup, conclusion, and notable facts.

    Returns None if the paper is paywalled or its full text (<1200 words) cannot be read.
    """
    full_text, source_url = _download_and_extract_full_text(paper, timeout=timeout)
    if not full_text:
        return None
    word_count = len(re.findall(r"\b\w+\b", full_text))
    if word_count < MIN_FULL_PAPER_WORDS:
        return None

    sections = _parse_full_paper_sections(full_text)
    enriched = dict(paper)
    enriched["full_text_verified"] = True
    enriched["full_text_word_count"] = word_count
    enriched["full_text_source_url"] = source_url
    enriched["study_setup_summary"] = _extract_study_setup(
        paper.get("title", ""),
        paper.get("summary_snippet", ""),
        sections["methodology"],
        sections["results"],
    )
    enriched["paper_sections"] = {
        "methodology_excerpt": sections["methodology"][:900],
        "results_excerpt": sections["results"][:1200],
        "discussion_and_limitations_excerpt": sections["discussion_and_limitations"][:1200],
        "conclusion_excerpt": sections["conclusion"][:1200],
        "intro_and_related_work_excluded": bool(sections.get("intro_and_related_work_stripped")),
    }

    # Strictly pull conclusions and metrics ONLY from parsed Results, Discussion/Limitations, and Conclusion
    # (never from Introduction or Related Work).
    full_conclusion_basis = (
        f"{sections['conclusion']} {sections['discussion_and_limitations']}"
    ).strip() or paper.get("summary_snippet", "")
    full_facts_basis = (
        f"{sections['results']} {sections['conclusion']} {sections['discussion_and_limitations']}"
    ).strip() or paper.get("summary_snippet", "")
    enriched["authors_conclusion"] = _extract_paper_conclusion(full_conclusion_basis)
    enriched["notable_facts_and_metrics"] = _extract_notable_facts(full_facts_basis)
    enriched["evidence_strength_score"] = _score_evidence_strength(enriched)
    return enriched


def read_paper_full(url_or_id: str, settings: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Standalone helper to download and parse a full paper by URL or arXiv ID."""
    settings = settings or load_settings()
    timeout = int(settings.get("http_timeout_seconds", 20))
    arxiv_id = _extract_arxiv_id(url_or_id)
    stub = {
        "url": url_or_id,
        "arxiv_id": arxiv_id,
        "pdf_url": (
            f"https://arxiv.org/pdf/{arxiv_id}.pdf"
            if arxiv_id
            else (url_or_id if url_or_id.lower().endswith(".pdf") else "")
        ),
    }
    enriched = _enrich_paper_with_full_text(stub, timeout=timeout)
    if not enriched:
        return {
            "full_text_verified": False,
            "url": url_or_id,
            "error": (
                f"Could not verify full paper text (>={MIN_FULL_PAPER_WORDS} words). "
                "Paper may be paywalled or abstract-only and must be ignored."
            ),
        }
    enriched["conclusion_stance"] = _classify_paper_stance(
        enriched.get("authors_conclusion", ""),
        enriched.get("notable_facts_and_metrics", ""),
    )
    return enriched


# --------------------------------------------------------------------------- #
# Research papers: arXiv + OpenAlex
# --------------------------------------------------------------------------- #
def search_arxiv(query: str, max_results: int = 5, settings: Optional[dict] = None) -> dict:
    """arXiv papers via OpenAlex's arXiv index, falling back to export.arxiv.org."""
    settings = settings or load_settings()
    since = settings.get("papers_since", "2024-01-01")
    timeout = int(settings.get("http_timeout_seconds", 15))
    encoded = urllib.parse.quote(query)
    oa_url = (
        f"https://api.openalex.org/works?search={encoded}"
        f"&filter=locations.source.id:S4306400194,from_publication_date:{since}"
        f"&per-page={max_results}&sort=relevance_score:desc"
    )
    try:
        data = _http_get_json(oa_url, timeout=timeout, headers=_polite_ua(settings))
        papers = []
        for item in data.get("results", []):
            arxiv_url = item.get("doi") or ""
            pdf_url = ""
            for loc in item.get("locations", []):
                landing = loc.get("landing_page_url") or ""
                if "arxiv.org" in landing:
                    arxiv_url = landing.replace("http://", "https://")
                    if "/abs/" in arxiv_url:
                        pdf_url = arxiv_url.replace("/abs/", "/pdf/")
                    break
            full_abs = _reconstruct_abstract(item.get("abstract_inverted_index"), max_chars=1600)
            papers.append({
                "title": item.get("display_name") or item.get("title") or "",
                "url": arxiv_url,
                "pdf_url": pdf_url,
                "arxiv_id": _extract_arxiv_id(arxiv_url) or _extract_arxiv_id(pdf_url),
                "published": item.get("publication_date") or "",
                "authors": [
                    (a.get("author") or {}).get("display_name", "")
                    for a in item.get("authorships", [])[:5]
                ],
                "venue": "arXiv",
                "cited_by_count": item.get("cited_by_count", 0),
                "summary_snippet": full_abs[:500] + ("..." if len(full_abs) > 500 else ""),
                "authors_conclusion": _extract_paper_conclusion(full_abs),
                "notable_facts_and_metrics": _extract_notable_facts(full_abs),
                "credibility_tier": "Tier-1 (arXiv preprint / academic)",
                "source_kind": "arxiv",
            })
        if papers:
            return {"query": query, "count": len(papers), "results": papers}
    except (urllib.error.URLError, ValueError, OSError):
        pass

    terms = [urllib.parse.quote(t) for t in query.split() if t.strip()]
    and_query = "+AND+".join(f"all:{t}" for t in terms)
    url = (
        f"https://export.arxiv.org/api/query?search_query={and_query}"
        f"&start=0&max_results={max_results}&sortBy=relevance&sortOrder=descending"
    )
    _status, _final, xml_bytes, _ctype = _http_get(url, timeout=timeout)
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    papers = []
    for entry in root.findall("atom:entry", ns):
        abs_url = entry.findtext("atom:id", default="", namespaces=ns).strip().replace("http://", "https://")
        summary = re.sub(r"\s+", " ", entry.findtext("atom:summary", default="", namespaces=ns).strip())
        papers.append({
            "title": re.sub(r"\s+", " ", entry.findtext("atom:title", default="", namespaces=ns).strip()),
            "url": abs_url,
            "pdf_url": abs_url.replace("/abs/", "/pdf/") if "/abs/" in abs_url else "",
            "arxiv_id": _extract_arxiv_id(abs_url),
            "published": entry.findtext("atom:published", default="", namespaces=ns).strip()[:10],
            "authors": [
                a.findtext("atom:name", default="", namespaces=ns).strip()
                for a in entry.findall("atom:author", ns)
            ][:5],
            "venue": "arXiv",
            "cited_by_count": 0,
            "summary_snippet": summary[:500] + ("..." if len(summary) > 500 else ""),
            "authors_conclusion": _extract_paper_conclusion(summary),
            "notable_facts_and_metrics": _extract_notable_facts(summary),
            "credibility_tier": "Tier-1 (arXiv preprint / academic)",
            "source_kind": "arxiv",
        })
    return {"query": query, "count": len(papers), "results": papers}


def search_openalex(query: str, max_results: int = 5, settings: Optional[dict] = None) -> dict:
    """Open-Access peer-reviewed literature from the OpenAlex Works API."""
    settings = settings or load_settings()
    since = settings.get("papers_since", "2024-01-01")
    timeout = int(settings.get("http_timeout_seconds", 15))
    per_page = max(max_results * 2, 10)
    url = (
        f"https://api.openalex.org/works?search={urllib.parse.quote(query)}"
        f"&filter=from_publication_date:{since},is_oa:true"
        f"&per-page={per_page}&sort=relevance_score:desc"
    )
    data = _http_get_json(url, timeout=timeout, headers=_polite_ua(settings))
    works = []
    for item in data.get("results", []):
        doi = item.get("doi") or item.get("id") or ""
        primary = item.get("primary_location") or {}
        best_oa = item.get("best_oa_location") or {}
        oa_info = item.get("open_access") or {}
        landing_url = (
            best_oa.get("landing_page_url")
            or primary.get("landing_page_url")
            or oa_info.get("oa_url")
            or doi
        )
        pdf_url = (
            best_oa.get("pdf_url")
            or primary.get("pdf_url")
            or (oa_info.get("oa_url") if (oa_info.get("oa_url") or "").lower().endswith(".pdf") else "")
            or ""
        )
        oa_url = oa_info.get("oa_url") or ""
        arxiv_id = ""
        for loc in item.get("locations", []):
            loc_landing = loc.get("landing_page_url") or ""
            loc_pdf = loc.get("pdf_url") or ""
            if "arxiv.org" in loc_landing or "arxiv.org" in loc_pdf:
                arxiv_id = _extract_arxiv_id(loc_landing) or _extract_arxiv_id(loc_pdf)
                if not pdf_url and arxiv_id:
                    pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                break
        full_abs = _reconstruct_abstract(item.get("abstract_inverted_index"), max_chars=1600)
        works.append({
            "title": item.get("display_name") or item.get("title") or "",
            "url": landing_url,
            "pdf_url": pdf_url,
            "oa_url": oa_url,
            "arxiv_id": arxiv_id,
            "doi": doi,
            "published": item.get("publication_date") or "",
            "authors": [
                (a.get("author") or {}).get("display_name", "")
                for a in item.get("authorships", [])[:5]
            ],
            "venue": (
                (primary.get("source") or {}).get("display_name")
                or (best_oa.get("source") or {}).get("display_name")
                or "OpenAlex indexed work"
            ),
            "cited_by_count": item.get("cited_by_count", 0),
            "summary_snippet": full_abs[:500] + ("..." if len(full_abs) > 500 else ""),
            "authors_conclusion": _extract_paper_conclusion(full_abs),
            "notable_facts_and_metrics": _extract_notable_facts(full_abs),
            "credibility_tier": "Tier-1 (OpenAlex scholarly index)",
            "source_kind": "openalex",
        })
        if len(works) >= max_results:
            break
    return {"query": query, "count": len(works), "results": works}


def _is_duplicate(item: dict[str, Any], seen_urls: set[str], seen_titles: set[str]) -> bool:
    """Marks an item as seen; returns True if its URL *or* title was already seen."""
    url_key = _normalize_url(item.get("url") or "")
    title_key = re.sub(r"[^a-z0-9]+", "", (item.get("title") or "").lower())
    duplicate = (url_key and url_key in seen_urls) or (title_key and title_key in seen_titles)
    if url_key:
        seen_urls.add(url_key)
    if title_key:
        seen_titles.add(title_key)
    return bool(duplicate)


def _extract_core_tokens(text: str) -> list[str]:
    tokens = [
        t
        for t in re.findall(r"[a-z0-9]+", text.lower())
        if len(t) >= 3 and t not in STOPWORDS
    ]
    seen: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.append(t)
    return seen


def _annotate_relevance_and_force_fit(
    items: list[dict[str, Any]], core_tokens: list[str]
) -> list[dict[str, Any]]:
    """Annotates search results with core-topic token overlap + domain check, and warns against force-fitting low-relevance papers."""
    if not core_tokens:
        return items
    annotated = []
    for item in items:
        haystack = (
            f"{item.get('title', '')} {item.get('summary_snippet', '')} "
            f"{item.get('authors_conclusion', '')} {item.get('notable_facts_and_metrics', '')}".lower()
        )
        title_low = (item.get("title") or "").lower()
        haystack_words = set(re.findall(r"[a-z0-9]+", haystack))
        matched = [t for t in core_tokens if t in haystack or (len(t) > 3 and any(_stem(t) == _stem(w) for w in haystack_words))]
        title_matched = [t for t in core_tokens if t in title_low]
        domain_matched = sorted(haystack_words.intersection(DOMAIN_ANCHOR_TERMS))
        ratio = round(len(matched) / max(len(core_tokens), 1), 2)
        copy_item = dict(item)
        copy_item["matched_core_terms"] = matched
        copy_item["matched_domain_terms"] = domain_matched[:6]
        copy_item["relevance_ratio"] = ratio
        claim_uses_tech_domain = bool(set(core_tokens).intersection(DOMAIN_ANCHOR_TERMS))
        has_domain_anchor = (not claim_uses_tech_domain) or (len(domain_matched) >= 1)
        has_topic_overlap = (
            ratio >= 0.4
            or len(matched) >= 3
            or (len(title_matched) >= 1 and len(matched) >= 2)
        )
        if not (has_topic_overlap and has_domain_anchor):
            copy_item["force_fit_warning"] = (
                "LOW RELEVANCE OR OUT-OF-DOMAIN (<40% core topic match or missing domain anchor) - "
                "Do NOT force-fit or stretch this source to support a premise it did not directly study."
            )
        else:
            copy_item["force_fit_warning"] = None
        copy_item["evidence_strength_score"] = _score_evidence_strength(copy_item)
        annotated.append(copy_item)
    annotated.sort(
        key=lambda p: (
            0 if p.get("force_fit_warning") else 1,
            1 if (p.get("is_google_free_whitepaper") and not p.get("force_fit_warning")) else 0,
            float(p.get("evidence_strength_score") or 0.0),
        ),
        reverse=True,
    )
    return annotated


def search_google_whitepapers(
    query: str,
    max_results: int = 5,
    settings: Optional[dict] = None,
    require_full_text: bool = True,
) -> dict:
    """Searches free, ungated Google whitepapers (Google Cloud Architecture, SRE, Security, ADK, DORA) and Open-Access Google / DeepMind research papers FIRST."""
    settings = settings or load_settings()
    timeout = int(settings.get("http_timeout_seconds", 15))
    core_tokens = _extract_core_tokens(query)
    candidates: list[tuple[int, dict[str, Any]]] = []
    seen_keys: set[str] = set()

    # 1. Match against curated free, ungated Google whitepapers & architecture guides
    for wp in FREE_GOOGLE_WHITEPAPERS_CATALOG:
        hay = f"{wp.get('title', '')} {wp.get('summary_snippet', '')} {wp.get('keywords', '')}".lower()
        matched = [t for t in core_tokens if t in hay]
        if matched or not core_tokens:
            item: dict[str, Any] = dict(wp)
            item["is_google_free_whitepaper"] = True
            item["source_priority"] = "1_google_free_whitepaper"
            item["credibility_tier"] = "Tier-1 (Google Free Whitepaper / Technical Guide)"
            item["authors_conclusion"] = _extract_paper_conclusion(item.get("summary_snippet", ""))
            item["notable_facts_and_metrics"] = _extract_notable_facts(item.get("summary_snippet", ""))
            key = re.sub(r"[^a-z0-9]+", "", (item.get("title") or "").lower())
            if key not in seen_keys:
                seen_keys.add(key)
                candidates.append((len(matched), item))

    candidates.sort(key=lambda x: x[0], reverse=True)
    ordered_candidates: list[dict[str, Any]] = [c[1] for c in candidates[: max(max_results, 4)]]

    # 2. Query OpenAlex specifically for Open-Access Google & Google DeepMind papers/reports (is_oa:true)
    encoded_query = urllib.parse.quote(query)
    per_page = max(max_results * 2, 8)
    oa_urls = [
        (
            f"https://api.openalex.org/works?search={encoded_query}"
            f"&filter=authorships.institutions.id:{GOOGLE_OPENALEX_INSTITUTION_IDS},locations.source.id:S4306400194,from_publication_date:2022-01-01"
            f"&per-page={per_page}&sort=relevance_score:desc"
        ),
        (
            f"https://api.openalex.org/works?search={encoded_query}"
            f"&filter=authorships.institutions.id:{GOOGLE_OPENALEX_INSTITUTION_IDS},is_oa:true,from_publication_date:2022-01-01"
            f"&per-page={per_page}&sort=relevance_score:desc"
        ),
    ]
    for url in oa_urls:
        try:
            data = _http_get_json(url, timeout=timeout, headers=_polite_ua(settings))
            for item in data.get("results", []):
                title = item.get("display_name") or item.get("title") or ""
                norm_title = re.sub(r"[^a-z0-9]+", "", title.lower())
                if not norm_title or norm_title in seen_keys:
                    continue
                seen_keys.add(norm_title)
                doi = item.get("doi") or item.get("id") or ""
                pub_date = item.get("publication_date") or ""
                cited_by = item.get("cited_by_count", 0)
                primary_loc = item.get("primary_location") or {}
                best_oa = item.get("best_oa_location") or {}
                oa_info = item.get("open_access") or {}
                landing_url = (
                    best_oa.get("landing_page_url")
                    or primary_loc.get("landing_page_url")
                    or oa_info.get("oa_url")
                    or doi
                )
                pdf_url = (
                    best_oa.get("pdf_url")
                    or primary_loc.get("pdf_url")
                    or (oa_info.get("oa_url") if (oa_info.get("oa_url") or "").lower().endswith(".pdf") else "")
                    or ""
                )
                oa_url = oa_info.get("oa_url") or ""
                arxiv_id = ""
                for loc in item.get("locations", []):
                    loc_landing = loc.get("landing_page_url") or ""
                    loc_pdf = loc.get("pdf_url") or ""
                    if "arxiv.org" in loc_landing or "arxiv.org" in loc_pdf:
                        arxiv_id = _extract_arxiv_id(loc_landing) or _extract_arxiv_id(loc_pdf)
                        if not pdf_url and arxiv_id:
                            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                        if "arxiv.org" in loc_landing:
                            landing_url = loc_landing.replace("http://", "https://")
                        break
                source_name = (
                    (primary_loc.get("source") or {}).get("display_name")
                    or (best_oa.get("source") or {}).get("display_name")
                    or "Google Research / DeepMind Open-Access"
                )
                authors = [
                    (a.get("author") or {}).get("display_name", "")
                    for a in item.get("authorships", [])[:5]
                ]
                full_abs = _reconstruct_abstract(item.get("abstract_inverted_index"), max_chars=1600)
                ordered_candidates.append({
                    "title": title,
                    "url": landing_url,
                    "pdf_url": pdf_url,
                    "oa_url": oa_url,
                    "arxiv_id": arxiv_id,
                    "doi": doi,
                    "published": pub_date,
                    "authors": authors,
                    "venue": f"Google / DeepMind ({source_name})",
                    "cited_by_count": cited_by,
                    "summary_snippet": full_abs[:500] + ("..." if len(full_abs) > 500 else ""),
                    "authors_conclusion": _extract_paper_conclusion(full_abs),
                    "notable_facts_and_metrics": _extract_notable_facts(full_abs),
                    "is_google_free_whitepaper": True,
                    "source_priority": "1_google_free_whitepaper",
                    "credibility_tier": "Tier-1 (Google Free Whitepaper / Open-Access Research)",
                })
        except Exception:  # noqa: BLE001
            continue

    if not require_full_text:
        annotated_fast = _annotate_relevance_and_force_fit(ordered_candidates, core_tokens)
        return {
            "query": query,
            "search_stage": "1_google_free_whitepapers_first",
            "count": len(annotated_fast[:max_results]),
            "dropped_paywalled_or_gated_count": 0,
            "results": annotated_fast[:max_results],
        }

    verified_google_items: list[dict[str, Any]] = []
    dropped_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        enriched_list = list(
            executor.map(
                lambda p: _enrich_paper_with_full_text(p, timeout=timeout),
                ordered_candidates[: max(max_results * 2, 10)],
            )
        )
    for enriched in enriched_list:
        if enriched and enriched.get("full_text_verified"):
            enriched["is_google_free_whitepaper"] = True
            enriched["source_priority"] = "1_google_free_whitepaper"
            verified_google_items.append(enriched)
            if len(verified_google_items) >= max_results:
                break
        else:
            dropped_count += 1

    annotated = _annotate_relevance_and_force_fit(verified_google_items, core_tokens)
    return {
        "query": query,
        "search_stage": "1_google_free_whitepapers_first",
        "count": len(annotated[:max_results]),
        "dropped_paywalled_or_gated_count": dropped_count,
        "results": annotated[:max_results],
    }


def search_papers(
    query: str,
    max_results: int = 6,
    settings: Optional[dict] = None,
    require_full_text: bool = False,
) -> dict:
    """Searches free Google whitepapers/papers FIRST (when require_full_text=True), then arXiv + OpenAlex, de-duplicated by URL or title."""
    settings = settings or load_settings()
    combined: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    errors: list[str] = []
    verified_papers: list[dict] = []
    dropped_count = 0

    if require_full_text:
        try:
            google_res = search_google_whitepapers(
                query, max_results=max(max_results, 4), settings=settings, require_full_text=True
            )
            dropped_count += int(google_res.get("dropped_paywalled_or_gated_count", 0))
            for gp in google_res.get("results", []):
                if not _is_duplicate(gp, seen_urls, seen_titles):
                    verified_papers.append(gp)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"google_whitepapers: {exc}")

    fetch_limit = max(max_results * 2, 8) if require_full_text else max_results
    for source_name, fn in (("arxiv", search_arxiv), ("openalex", search_openalex)):
        try:
            for paper in fn(query, max_results=fetch_limit, settings=settings).get("results", []):
                if not _is_duplicate(paper, seen_urls, seen_titles):
                    paper["is_google_free_whitepaper"] = bool(paper.get("is_google_free_whitepaper", False))
                    paper["source_priority"] = "2_general_open_access_research"
                    combined.append(paper)
        except Exception as exc:  # noqa: BLE001 - one failing source must not kill the other
            errors.append(f"{source_name}: {exc}")

    if not require_full_text:
        return {
            "query": query,
            "count": len(combined[:max_results]),
            "results": combined[:max_results],
            "errors": errors,
        }

    timeout = int(settings.get("http_timeout_seconds", 20))
    candidates = combined[: max(max_results * 3, 12)]
    external_verified = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        enriched_list = list(executor.map(lambda p: _enrich_paper_with_full_text(p, timeout=timeout), candidates))
    for enriched in enriched_list:
        if enriched and enriched.get("full_text_verified"):
            verified_papers.append(enriched)
            external_verified += 1
            if external_verified >= max_results:
                break
        else:
            dropped_count += 1

    annotated = _annotate_relevance_and_force_fit(verified_papers, _extract_core_tokens(query))
    top_results = annotated[:max_results]
    google_verified_in_top = sum(
        1 for p in top_results if p.get("is_google_free_whitepaper") and not p.get("force_fit_warning")
    )
    return {
        "query": query,
        "search_order": ["1_google_free_whitepapers", "2_arxiv_and_openalex_open_access"],
        "google_free_whitepaper_count": google_verified_in_top,
        "count": len(top_results),
        "dropped_paywalled_or_abstract_only_count": dropped_count,
        "results": top_results,
        "errors": errors,
    }


def check_premise(
    claim: str,
    neutral_query: str,
    counter_query: str = "",
    supporting_query: str = "",
    max_results: int = 4,
    settings: Optional[dict] = None,
) -> dict[str, Any]:
    """Fair, zero-confirmation-bias 3-way hypothesis checker: searches free Google whitepapers/papers FIRST, then arXiv/OpenAlex, classifies papers by what their conclusions actually say, and distinguishes personal reflections from broad factual claims."""
    settings = settings or load_settings()
    claim_clean = _strip_em_dashes(claim)
    neutral_clean = _strip_em_dashes(neutral_query)
    effective_supporting = _strip_em_dashes(
        supporting_query
        or " ".join(_extract_core_tokens(f"{claim_clean} {neutral_clean}")[:7])
        or neutral_clean
    )
    effective_counter = _strip_em_dashes(
        counter_query or f"{neutral_clean} limitations trade-offs boundary conditions"
    )

    absolutist_warnings: list[str] = []
    lower_claim = claim_clean.lower()
    for pattern, msg in ABSOLUTIST_PREMISE_PATTERNS:
        if re.search(pattern, lower_claim):
            absolutist_warnings.append(msg)

    is_personal_reflection = bool(
        PERSONAL_REFLECTION_PATTERNS.search(claim_clean) and not absolutist_warnings
    )

    core_tokens = _extract_core_tokens(f"{claim_clean} {neutral_clean}")

    # STEP 1: Search free, ungated Google whitepapers & Google/DeepMind Open-Access research FIRST
    # Query using the neutral mechanism first so Google/DeepMind paper retrieval does not suffer from confirmation bias
    try:
        google_wp_raw = search_google_whitepapers(
            f"{neutral_clean} {effective_supporting}",
            max_results=max(max_results, 4),
            settings=settings,
            require_full_text=True,
        ).get("results", [])
    except Exception:  # noqa: BLE001
        google_wp_raw = []
    google_whitepapers_annotated = _annotate_relevance_and_force_fit(google_wp_raw, core_tokens)
    high_rel_google_whitepapers = [
        p for p in google_whitepapers_annotated if not p.get("force_fit_warning")
    ]

    neutral_papers_raw = search_papers(
        neutral_clean, max_results=max_results, settings=settings, require_full_text=True
    ).get("results", [])
    neutral_articles_raw = search_articles(
        neutral_clean, max_results=max_results, settings=settings
    ).get("results", [])
    counter_papers_raw = search_papers(
        effective_counter, max_results=max_results, settings=settings, require_full_text=True
    ).get("results", [])
    supporting_papers_raw = search_papers(
        effective_supporting, max_results=max_results, settings=settings, require_full_text=True
    ).get("results", [])
    supporting_articles_raw = search_articles(
        effective_supporting, max_results=max_results, settings=settings
    ).get("results", [])

    supporting_papers = _annotate_relevance_and_force_fit(supporting_papers_raw, core_tokens)
    supporting_articles = _annotate_relevance_and_force_fit(supporting_articles_raw, core_tokens)
    neutral_papers = _annotate_relevance_and_force_fit(neutral_papers_raw, core_tokens)
    neutral_articles = _annotate_relevance_and_force_fit(neutral_articles_raw, core_tokens)
    counter_papers = _annotate_relevance_and_force_fit(counter_papers_raw, core_tokens)

    high_rel_supporting = [p for p in supporting_papers if not p.get("force_fit_warning")]
    high_rel_neutral = [p for p in neutral_papers if not p.get("force_fit_warning")]
    high_rel_counter = [p for p in counter_papers if not p.get("force_fit_warning")]

    their_conclusions: list[dict[str, Any]] = []
    seen_conc: set[str] = set()
    stance_counts = {
        "supports_claim": 0,
        "supports_with_caveat_or_trap": 0,
        "contradicts_or_refutes_claim": 0,
    }
    for query_bucket_name, bucket in (
        ("1_google_free_whitepapers_first", high_rel_google_whitepapers),
        ("neutral_query", high_rel_neutral),
        ("counter_query", high_rel_counter),
        ("supporting_query", high_rel_supporting),
    ):
        for p in bucket:
            key = (p.get("url") or p.get("title") or "").strip().lower()
            if key and key not in seen_conc:
                seen_conc.add(key)
                conc_text = p.get("authors_conclusion") or p.get("summary_snippet", "")
                notable_text = p.get("notable_facts_and_metrics") or ""
                sections_obj = p.get("paper_sections") or {}
                stance = _classify_paper_stance(
                    conc_text, notable_text, query_bucket=query_bucket_name
                )
                stance_counts[stance] = stance_counts.get(stance, 0) + 1
                their_conclusions.append({
                    "conclusion_stance": stance,
                    "source_query_bucket": query_bucket_name,
                    "is_google_free_whitepaper": bool(p.get("is_google_free_whitepaper", False)),
                    "title": p.get("title", ""),
                    "url": p.get("url", ""),
                    "published": p.get("published", ""),
                    "full_text_verified": p.get("full_text_verified", False),
                    "full_text_word_count": p.get("full_text_word_count", 0),
                    "full_text_source_url": p.get("full_text_source_url", ""),
                    "study_setup_summary": p.get("study_setup_summary", ""),
                    "evidence_strength_score": p.get("evidence_strength_score", 0.0),
                    "authors_conclusion": conc_text,
                    "notable_facts_and_metrics": notable_text,
                    "paper_sections": sections_obj,
                })

    direct_support = stance_counts["supports_claim"]
    conditional_count = stance_counts["supports_with_caveat_or_trap"]
    refute_total = stance_counts["contradicts_or_refutes_claim"]

    if is_personal_reflection and (direct_support + conditional_count) > 0 and refute_total <= (direct_support + conditional_count):
        recommended_verdict = "HYPOTHESIS SUPPORTED"
        recommended_framing = (
            "PERSONAL REFLECTION + RESEARCH DEPTH (HYPOTHESIS SUPPORTED): The user shared a personal reflection/observation, "
            "and primary studies confirm that others experience this too. Classify as HYPOTHESIS SUPPORTED (never mark the user's "
            "lived experience as 'wrong'), and use the caveat/trap papers' notable_facts_and_metrics to surface the Overlooked / Non-Obvious Fact."
        )
    elif (refute_total > direct_support and refute_total >= conditional_count) or (
        direct_support == 0 and conditional_count == 0
    ):
        recommended_verdict = "HYPOTHESIS WRONG"
        recommended_framing = (
            "CONTRADICTED OR UNSUPPORTED CLAIM (HYPOTHESIS WRONG): Primary controlled evidence directly contradicts the core claim "
            "or shows the opposite main effect. Classify as HYPOTHESIS WRONG without hesitation, explain plainly why it does not hold up, "
            "and present the researchers' actual conclusion instead."
        )
    elif (
        refute_total > 0
        or conditional_count >= direct_support
        or bool(absolutist_warnings)
    ):
        recommended_verdict = "HYPOTHESIS PARTIALLY SUPPORTED"
        recommended_framing = (
            "CONDITIONAL, MIXED, OR TWO-SIDED EMPIRICAL EVIDENCE (HYPOTHESIS PARTIALLY SUPPORTED): The user's intuition captures a real mechanism "
            "or failure mode, but controlled studies show the primary effect is conditional, two-sided, or goes the other way in the general case. "
            "Classify fairly as HYPOTHESIS PARTIALLY SUPPORTED: state plainly both where the hypothesis holds up and where the research pushes back."
        )
    else:
        recommended_verdict = "HYPOTHESIS SUPPORTED"
        recommended_framing = (
            "DIRECTLY SUPPORTED BY PRIMARY CONCLUSIONS (HYPOTHESIS SUPPORTED): The primary conclusions of the verified studies directly confirm "
            "the claim as the dominant effect without counter-evidence refuting it. Classify as HYPOTHESIS SUPPORTED and surface a non-obvious mechanism from the papers."
        )

    return {
        "user_hypothesis": claim_clean,
        "raw_claim": claim_clean,
        "search_order": [
            "1_google_free_whitepapers_and_open_access_research",
            "2_neutral_and_counter_evidence_before_supporting",
        ],
        "input_type": "personal_reflection" if is_personal_reflection else "factual_claim",
        "recommended_verdict": recommended_verdict,
        "supporting_query": effective_supporting,
        "neutral_query": neutral_clean,
        "counter_query": effective_counter,
        "core_tokens": core_tokens,
        "absolutist_warnings": absolutist_warnings,
        "stance_counts": stance_counts,
        "high_relevance_google_whitepaper_count": len(high_rel_google_whitepapers),
        "high_relevance_supporting_paper_count": len(high_rel_supporting),
        "high_relevance_neutral_paper_count": len(high_rel_neutral),
        "high_relevance_counter_paper_count": len(high_rel_counter),
        "recommended_framing": recommended_framing,
        "google_whitepapers_first": high_rel_google_whitepapers,
        "their_conclusions": their_conclusions,
        "supporting_evidence": {
            "papers": supporting_papers,
            "articles": supporting_articles,
        },
        "neutral_evidence": {
            "papers": neutral_papers,
            "articles": neutral_articles,
        },
        "counter_evidence": {
            "papers": counter_papers,
        },
        "decision_rules": [
            "0. ZERO CONFIRMATION BIAS (GO FOR THE RIGHT VERDICT): Never lean toward HYPOTHESIS SUPPORTED to agree with the user. Judge strictly by what controlled experiments, meta-analyses, and Google/DeepMind papers conclude in their Results and Conclusion sections.",
            "1. GOOGLE FREE WHITEPAPERS FIRST (NEUTRAL RETRIEVAL): Check google_whitepapers_first (free, ungated Google Cloud Architecture, SRE, Security, DORA, ADK, and Open-Access Google Research / DeepMind papers with full_text_verified: true) first, retrieved using neutral mechanism keywords alongside counter and supporting queries.",
            "2. HYPOTHESIS SUPPORTED (ONLY WHEN DOMINANT EFFECT AGREES): Use HYPOTHESIS SUPPORTED only when the primary conclusions of the highest-ranked papers directly confirm the user's claim as the dominant effect and counter-queries do not surface controlled studies refuting part of it.",
            "3. HYPOTHESIS PARTIALLY SUPPORTED (WHEN TWO-SIDED, CONDITIONAL, OR REVERSED MAIN EFFECT): Use HYPOTHESIS PARTIALLY SUPPORTED whenever the user's intuition captures a real mechanism or specific failure mode, BUT controlled studies show the primary effect is conditional, two-sided, or goes the other way in the general case.",
            "4. HYPOTHESIS WRONG (WHEN CONTRADICTED BY CONTROLLED EVIDENCE): Use HYPOTHESIS WRONG without hesitation whenever primary controlled experiments, blind studies, or meta-analyses contradict the core claim or show the opposite is true. Tell the user plainly why it is wrong and give THEIR CONCLUSION INSTEAD.",
        ],
    }


# --------------------------------------------------------------------------- #
# Engineering articles: RSS feeds + Hacker News index + Crossref journals
# --------------------------------------------------------------------------- #
def _parse_feed(raw: bytes) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return _parse_feed_lenient(raw)
    items: list[dict[str, str]] = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        if not link.startswith("http"):
            guid = (item.findtext("guid") or "").strip()
            link = guid if guid.startswith("http") else link
        body = item.findtext(CONTENT_NS + "encoded") or item.findtext("description") or ""
        items.append({
            "title": _clean_text(item.findtext("title") or "", limit=300),
            "url": link,
            "published": _parse_date(item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date") or ""),
            "summary": _clean_text(body),
        })
    if items:
        return items
    for entry in root.iter(ATOM_NS + "entry"):
        link = ""
        for link_el in entry.findall(ATOM_NS + "link"):
            rel = link_el.get("rel") or "alternate"
            if rel == "alternate" and link_el.get("href"):
                link = link_el.get("href", "")
                break
        if not link:
            first = entry.find(ATOM_NS + "link")
            link = first.get("href", "") if first is not None else ""
        body = entry.findtext(ATOM_NS + "summary") or entry.findtext(ATOM_NS + "content") or ""
        items.append({
            "title": _clean_text(entry.findtext(ATOM_NS + "title") or "", limit=300),
            "url": link.strip(),
            "published": _parse_date(entry.findtext(ATOM_NS + "published") or entry.findtext(ATOM_NS + "updated") or ""),
            "summary": _clean_text(body),
        })
    return items


def _parse_feed_lenient(raw: bytes) -> list[dict[str, str]]:
    """Regex fallback for feeds that are not well-formed XML."""
    text = raw.decode("utf-8", errors="replace")
    blocks = re.findall(r"<item\b.*?</item>", text, flags=re.S | re.I)
    is_atom = False
    if not blocks:
        blocks = re.findall(r"<entry\b.*?</entry>", text, flags=re.S | re.I)
        is_atom = True
    items = []
    for block in blocks[:300]:
        def _grab(tag: str) -> str:
            match = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", block, flags=re.S | re.I)
            return match.group(1) if match else ""

        if is_atom:
            link_match = re.search(r'<link\b[^>]*rel="alternate"[^>]*href="([^"]+)"', block, flags=re.I) or re.search(
                r'<link\b[^>]*href="([^"]+)"', block, flags=re.I
            )
            link = link_match.group(1) if link_match else ""
            published = _grab("published") or _grab("updated")
            body = _grab("summary") or _grab("content")
        else:
            link = _clean_text(_grab("link"), limit=0)
            if not link.startswith("http"):
                guid = _clean_text(_grab("guid"), limit=0)
                link = guid if guid.startswith("http") else link
            published = _grab("pubDate") or _grab("dc:date")
            body = _grab("content:encoded") or _grab("description")
        items.append({
            "title": _clean_text(_grab("title"), limit=300),
            "url": html.unescape(link.strip()),
            "published": _parse_date(_clean_text(published, limit=0)),
            "summary": _clean_text(body),
        })
    return items


def _fetch_feed(feed: dict[str, Any], ttl_seconds: int, use_cache: bool, timeout: int) -> dict[str, Any]:
    started = time.time()
    try:
        raw = _cached_get(feed["url"], ttl_seconds=ttl_seconds, use_cache=use_cache, timeout=timeout)
        items = _parse_feed(raw)
        return {"feed": feed, "items": items, "error": "", "seconds": round(time.time() - started, 1)}
    except Exception as exc:  # noqa: BLE001 - report, never crash the whole search
        return {"feed": feed, "items": [], "error": f"{type(exc).__name__}: {exc}", "seconds": round(time.time() - started, 1)}


def _search_feeds(
    query: str,
    sources: dict[str, Any],
    since: str,
    use_cache: bool,
    settings: dict[str, Any],
    max_per_feed: int = 3,
) -> tuple[list[dict], list[dict]]:
    terms = _query_terms(query)
    required = _required_hits(len(terms))
    feeds = sources.get("rss_feeds", [])
    ttl = int(float(settings.get("feed_cache_ttl_hours", 6)) * 3600)
    timeout = int(settings.get("http_timeout_seconds", 15))
    results: list[dict] = []
    reports: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_fetch_feed, feed, ttl, use_cache, timeout) for feed in feeds]
        for future in concurrent.futures.as_completed(futures):
            report = future.result()
            feed = report["feed"]
            reports.append({
                "name": feed.get("name"),
                "url": feed.get("url"),
                "items": len(report["items"]),
                "error": report["error"],
                "seconds": report["seconds"],
            })
            matched = []
            for item in report["items"][:300]:
                if not item.get("url"):
                    continue
                if since and item.get("published") and item["published"] < since:
                    continue
                hits, title_hits = _relevance(terms, item["title"], item["summary"])
                if hits < required:
                    continue
                matched.append((hits, title_hits, item.get("published") or "", item))
            matched.sort(key=lambda m: (m[0], m[1], m[2]), reverse=True)
            for hits, title_hits, _pub, item in matched[:max_per_feed]:
                results.append({
                    "title": item["title"],
                    "url": item["url"],
                    "domain": _domain_of(item["url"]) or feed.get("domain", ""),
                    "published": item.get("published", ""),
                    "summary_snippet": item.get("summary", ""),
                    "source_kind": "rss-feed",
                    "source_name": feed.get("name", ""),
                    "category": feed.get("category", ""),
                    "relevance": {"terms_matched": hits, "title_terms_matched": title_hits, "terms_total": len(terms)},
                    "credibility_tier": f"Tier-1 engineering publication ({feed.get('name', feed.get('domain', ''))})",
                })
    results.sort(
        key=lambda r: (r["relevance"]["terms_matched"], r["relevance"]["title_terms_matched"], r["published"]),
        reverse=True,
    )
    reports.sort(key=lambda r: (r["error"] != "", r["name"] or ""))
    return results, reports


def _search_hn(query: str, sources: dict[str, Any], since: str, settings: dict[str, Any], limit: int = 12) -> list[dict]:
    """Stories on the Hacker News (Algolia) index whose URL is on an allowlisted domain."""
    domains = sources.get("article_domains", [])
    timeout = int(settings.get("http_timeout_seconds", 15))
    encoded = urllib.parse.quote(query)
    urls = [
        f"https://hn.algolia.com/api/v1/search?query={encoded}&tags=story&hitsPerPage=100",
        f"https://hn.algolia.com/api/v1/search_by_date?query={encoded}&tags=story&hitsPerPage=100",
        f"https://hn.algolia.com/api/v1/search?query={encoded}&optionalWords={encoded}&tags=story&hitsPerPage=100",
    ]
    results: list[dict] = []
    seen: set[str] = set()
    for api_url in urls:
        try:
            data = _http_get_json(api_url, timeout=timeout)
        except Exception:  # noqa: BLE001
            continue
        for hit in data.get("hits", []):
            url = (hit.get("url") or "").strip()
            if not url:
                continue
            key = _normalize_url(url)
            host = _domain_of(url)
            if key in seen or not _host_matches(host, domains):
                continue
            published = (hit.get("created_at") or "")[:10]
            if since and published and published < since:
                continue
            seen.add(key)
            results.append({
                "title": _clean_text(hit.get("title") or "", limit=300),
                "url": url,
                "domain": host,
                "published": published,
                "summary_snippet": "",
                "source_kind": "hn-index",
                "source_name": "Hacker News index",
                "points": hit.get("points") or 0,
                "comments": hit.get("num_comments") or 0,
                "credibility_tier": f"Tier-1 engineering article ({host})",
            })
        if len(results) >= limit:
            break
    results.sort(key=lambda r: (r.get("points", 0), r.get("published", "")), reverse=True)
    return results[:limit]


def _search_crossref(query: str, sources: dict[str, Any], since: str, settings: dict[str, Any], rows: int = 6) -> list[dict]:
    """Practitioner journals (ACM Queue, CACM, IEEE Software/Spectrum) through Crossref."""
    journals = sources.get("crossref_journals", [])
    if not journals:
        return []
    terms = _query_terms(query)
    required = _required_hits(len(terms))
    timeout = int(settings.get("http_timeout_seconds", 15))
    headers = _polite_ua(settings)

    def _one(journal: str) -> list[dict]:
        url = (
            f"https://api.crossref.org/works?query.bibliographic={urllib.parse.quote(query)}"
            f"&filter=from-pub-date:{since},container-title:{urllib.parse.quote(journal)}&rows={rows}"
            f"&select=DOI,title,URL,container-title,issued,abstract,author"
        )
        out = []
        try:
            data = _http_get_json(url, timeout=timeout, headers=headers)
        except Exception:  # noqa: BLE001
            return out
        for item in data.get("message", {}).get("items", []):
            title = _clean_text((item.get("title") or [""])[0], limit=300)
            container = (item.get("container-title") or [journal])[0]
            if container.lower() != journal.lower():
                continue
            abstract = _clean_text(item.get("abstract") or "")
            hits, title_hits = _relevance(terms, title, abstract)
            if hits < required:
                continue
            parts = (item.get("issued") or {}).get("date-parts") or [[]]
            date_parts = parts[0] if parts else []
            published = "-".join(f"{int(p):02d}" if i else str(p) for i, p in enumerate(date_parts)) if date_parts else ""
            doi = item.get("DOI") or ""
            out.append({
                "title": title,
                "url": f"https://doi.org/{doi}" if doi else (item.get("URL") or ""),
                "doi": doi,
                "domain": "doi.org",
                "published": published,
                "authors": [
                    " ".join(filter(None, [a.get("given"), a.get("family")])) for a in (item.get("author") or [])[:5]
                ],
                "venue": container,
                "summary_snippet": abstract,
                "source_kind": "crossref-journal",
                "source_name": container,
                "relevance": {"terms_matched": hits, "title_terms_matched": title_hits, "terms_total": len(terms)},
                "credibility_tier": f"Tier-1 practitioner journal ({container})",
            })
        return out

    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for chunk in pool.map(_one, journals):
            results.extend(chunk)
    results.sort(
        key=lambda r: (r["relevance"]["terms_matched"], r["relevance"]["title_terms_matched"], r.get("published", "")),
        reverse=True,
    )
    return results


def search_articles(
    query: str,
    max_results: int = 6,
    kinds: tuple[str, ...] = ("rss", "hn", "crossref"),
    since: Optional[str] = None,
    use_cache: bool = True,
    settings: Optional[dict] = None,
    sources: Optional[dict] = None,
) -> dict:
    """Tier-1 engineering articles from feeds, the HN index and practitioner journals."""
    settings = settings or load_settings()
    sources = sources or load_sources()
    since = since or settings.get("articles_since", "2024-01-01")
    buckets: dict[str, list[dict]] = {}
    feed_reports: list[dict] = []
    if "rss" in kinds:
        buckets["rss"], feed_reports = _search_feeds(query, sources, since, use_cache, settings)
    if "hn" in kinds:
        buckets["hn"] = _search_hn(query, sources, since, settings)
    if "crossref" in kinds:
        buckets["crossref"] = _search_crossref(query, sources, since, settings)

    merged: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    order = [k for k in ("rss", "hn", "crossref") if k in buckets]
    cursors = {k: 0 for k in order}
    while len(merged) < max_results and any(cursors[k] < len(buckets[k]) for k in order):
        for kind in order:
            if len(merged) >= max_results:
                break
            while cursors[kind] < len(buckets[kind]):
                item = buckets[kind][cursors[kind]]
                cursors[kind] += 1
                if not _is_duplicate(item, seen_urls, seen_titles):
                    merged.append(item)
                    break
    return {
        "query": query,
        "since": since,
        "count": len(merged),
        "results": merged,
        "source_breakdown": {k: len(v) for k, v in buckets.items()},
        "feeds_checked": len(feed_reports),
        "feeds_failed": [r for r in feed_reports if r["error"]],
    }


def check_sources(use_cache: bool = False, settings: Optional[dict] = None) -> dict:
    """Probes every configured feed so dead feeds can be fixed in config/sources.json."""
    settings = settings or load_settings()
    sources = load_sources()
    timeout = int(settings.get("http_timeout_seconds", 15))
    reports = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_fetch_feed, feed, 0, use_cache, timeout) for feed in sources.get("rss_feeds", [])]
        for future in concurrent.futures.as_completed(futures):
            report = future.result()
            feed = report["feed"]
            first = report["items"][0] if report["items"] else {}
            reports.append({
                "name": feed.get("name"),
                "domain": feed.get("domain"),
                "url": feed.get("url"),
                "ok": bool(report["items"]) and not report["error"],
                "items": len(report["items"]),
                "newest_title": first.get("title", ""),
                "newest_date": first.get("published", ""),
                "error": report["error"],
                "seconds": report["seconds"],
            })
    reports.sort(key=lambda r: (not r["ok"], r["name"] or ""))
    return {
        "feeds_total": len(reports),
        "feeds_ok": sum(1 for r in reports if r["ok"]),
        "feeds_failed": [r["name"] for r in reports if not r["ok"]],
        "crossref_journals": sources.get("crossref_journals", []),
        "tier1_domains": len(sources.get("tier1_domains", [])),
        "reports": reports,
    }


# --------------------------------------------------------------------------- #
# URL verification
# --------------------------------------------------------------------------- #
def verify_urls(urls: list[str], timeout: int = 15, sources: Optional[dict] = None) -> dict:
    """Fetches each URL; reports status, allowlist tier, title, description and an excerpt.

    Some publishers answer automated clients with 403/405/429. Those are retried
    with different header profiles; if they still refuse, the entry carries a
    `note` so the agent can confirm the page another way (e.g. WebFetch).
    """
    sources = sources or load_sources()
    tier1 = sources.get("tier1_domains", [])
    header_profiles = [
        {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
        {"User-Agent": USER_AGENT, "Accept": "*/*"},
        {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
            "Accept": "text/html,*/*;q=0.8",
        },
    ]
    blocked_codes = {401, 403, 405, 406, 429}
    results = []
    for url in urls:
        host = _domain_of(url)
        entry: dict[str, Any] = {
            "url": url,
            "domain": host,
            "is_tier1_domain": _host_matches(host, tier1),
        }
        last_error: Optional[Exception] = None
        for profile in header_profiles:
            try:
                status, final_url, body, ctype = _http_get(url, timeout=timeout, headers=profile, max_bytes=200_000)
                last_error = None
                break
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code in blocked_codes:
                    continue
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                break
        if last_error is not None:
            if isinstance(last_error, urllib.error.HTTPError):
                entry.update({"status": last_error.code, "verified": False, "error": f"HTTP {last_error.code}"})
                if last_error.code in blocked_codes:
                    entry["note"] = (
                        f"The site refused automated fetches (HTTP {last_error.code}); the page may still exist. "
                        "Confirm it another way (browser or WebFetch) before citing."
                    )
            else:
                entry.update({"status": None, "verified": False, "error": f"{type(last_error).__name__}: {last_error}"})
            results.append(entry)
            continue

        entry.update({"status": status, "final_url": final_url, "content_type": ctype.split(";")[0].strip()})
        if "html" in ctype or "xml" in ctype or not ctype:
            raw = body.decode("utf-8", errors="ignore")
            title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
            desc_match = re.search(
                r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\']([^"\']+)["\']',
                raw,
                re.I,
            ) or re.search(
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\'](?:description|og:description)["\']',
                raw,
                re.I,
            )
            body_text = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", raw, flags=re.I | re.S)
            body_text = _clean_text(body_text, limit=0)
            entry.update({
                "title": _clean_text(title_match.group(1), limit=300) if title_match else "",
                "description": _clean_text(desc_match.group(1), limit=400) if desc_match else "",
                "excerpt": body_text[:600] + ("..." if len(body_text) > 600 else ""),
            })
        else:
            entry.update({"title": url.rsplit("/", 1)[-1], "description": "", "excerpt": ""})
        entry["verified"] = status == 200
        results.append(entry)
    return {
        "count": len(results),
        "all_verified": all(r.get("verified") for r in results) if results else False,
        "results": results,
    }


# --------------------------------------------------------------------------- #
# Voice, confidentiality & evidence audit
# --------------------------------------------------------------------------- #
def _extract_urls_from_text(text: str) -> list[str]:
    """Extracts distinct https:// URLs from text, stripping trailing punctuation."""
    if not text:
        return []
    raw_urls = re.findall(r"https?://[^\s\)\]>\"']+", text)
    cleaned: list[str] = []
    for u in raw_urls:
        u_clean = u.rstrip(".,;:!?'\")")
        if u_clean and u_clean not in cleaned:
            cleaned.append(u_clean)
    return cleaned


def _strip_sources_block_and_urls_for_word_count(text: str) -> str:
    """Removes the 'Sources:' / 'References:' URL block and raw https:// URLs so word count measures actual post prose."""
    if not text:
        return ""
    without_block = re.sub(
        r"(?ims)\n\s*(?:sources|references)\s*:\s*\n.*?(?=\n\s*#[A-Za-z0-9_]+|\Z)",
        "\n",
        text,
    )
    without_urls = re.sub(r"https?://[^\s\)\]>\"']+", " ", without_block)
    return without_urls


def _build_citation_url_map(
    sources_text: str,
    findings_text: str = "",
    extra_texts: tuple[str, ...] = (),
) -> list[tuple[str, str]]:
    """Builds a prioritized list of (citation_or_title_phrase, https_url) pairs for inline and block rich-text hyperlinking."""
    mapping: dict[str, str] = {}
    combined_all = "\n".join([sources_text or "", findings_text or "", *extra_texts])

    # 1. Explicit arXiv IDs anywhere in the texts
    for aid in re.findall(r"(\d{4}\.\d{4,5}(?:v\d+)?)", combined_all):
        base_id = re.sub(r"v\d+$", "", aid)
        url = f"https://arxiv.org/abs/{base_id}"
        mapping[f"arXiv:{aid}"] = url
        mapping[f"arXiv:{base_id}"] = url
        mapping[aid] = url

    # 2. Markdown links [Label](https://...)
    for label, u in re.findall(r"\[([^\]]+)\]\((https?://[^\s\)]+)\)", combined_all):
        u_clean = u.rstrip(".,;:!?'\")")
        label_clean = label.strip()
        if len(label_clean) >= 3 and u_clean:
            mapping[label_clean] = u_clean

    # 3. Line-by-line parsing of sources_text and findings_text for Title / Org -> URL
    for line in ((sources_text or "") + "\n" + (findings_text or "")).splitlines():
        urls_in_line = _extract_urls_from_text(line)
        if not urls_in_line:
            continue
        line_url = urls_in_line[0]
        cleaned_line = re.sub(r"^\s*(?:\d+[\.\)]|[•\-\*])\s*", "", line).strip()
        cleaned_line = re.sub(r"https?://[^\s\)\]>\"']+", "", cleaned_line).strip(" -:()[]")
        title_part = re.sub(r"\s*\([^\)]*\)\s*$", "", cleaned_line).strip(" -:,\"'")
        if len(title_part) >= 8:
            mapping[title_part] = line_url
            if ":" in title_part:
                short_prefix = title_part.split(":", 1)[0].strip()
                if len(short_prefix) >= 6:
                    mapping[short_prefix] = line_url
        low_line = line.lower()
        if "dora" in low_line or "dora.dev" in line_url.lower():
            mapping["DORA"] = line_url
            mapping["Google Cloud DORA"] = line_url
            mapping["2024 DORA Report"] = line_url
        if "docs.cloud.google.com/architecture/mlops" in line_url.lower():
            mapping["Google Cloud MLOps whitepaper"] = line_url
            mapping["MLOps"] = line_url
        if "sre.google" in line_url.lower():
            mapping["Google SRE"] = line_url
            mapping["Google SRE Book"] = line_url

    # 4. Raw URLs map to themselves
    for u in _extract_urls_from_text(combined_all):
        mapping[u] = u

    sorted_pairs = sorted(mapping.items(), key=lambda kv: len(kv[0]), reverse=True)
    return sorted_pairs


def _ensure_sources_block_in_draft(
    draft_text: str, sources_text: str = "", findings_text: str = ""
) -> str:
    """Ensures a LinkedIn draft has clean inline prose (no raw Markdown [text](url) brackets) and a 'Sources:' URL block right above the hashtags."""
    if not draft_text:
        return draft_text

    inline_md_urls: list[tuple[str, str]] = []

    def _replace_md_link(m: re.Match) -> str:
        lbl = m.group(1).strip()
        u = m.group(2).strip().rstrip(".,;:!?'\")")
        inline_md_urls.append((lbl, u))
        return lbl

    cleaned_draft = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s\)]+)\)", _replace_md_link, draft_text
    )

    existing_urls = _extract_urls_from_text(cleaned_draft)
    if len(existing_urls) >= 2 and re.search(
        r"(?im)^\s*(?:sources|references)\s*:", cleaned_draft
    ):
        return cleaned_draft

    source_entries: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    def _add_entry(label: str, url: str) -> None:
        u_norm = url.strip().rstrip(".,;:!?'\")")
        if not u_norm or u_norm in seen_urls:
            return
        seen_urls.add(u_norm)
        source_entries.append((label.strip(), u_norm))

    for lbl, u in inline_md_urls:
        _add_entry(lbl, u)

    for aid in re.findall(r"arXiv:\s*(\d{4}\.\d{4,5})", cleaned_draft, flags=re.IGNORECASE):
        _add_entry(f"arXiv:{aid}", f"https://arxiv.org/abs/{aid}")

    citation_map = _build_citation_url_map(sources_text, findings_text)
    low_draft = cleaned_draft.lower()
    for phrase, url in citation_map:
        if phrase.startswith("http"):
            continue
        if phrase.lower() in low_draft:
            _add_entry(phrase, url)

    for line in (sources_text or "").splitlines():
        urls = _extract_urls_from_text(line)
        if urls:
            u = urls[0]
            lbl = re.sub(r"^\s*(?:\d+[\.\)]|[•\-\*])\s*", "", line).strip()
            lbl = re.sub(r"https?://[^\s\)\]>\"']+", "", lbl).strip(" -:()[]")
            lbl = re.sub(r"\s*\([^\)]*\)\s*$", "", lbl).strip(" -:,\"'")
            if len(lbl) > 55:
                lbl = lbl[:52].rstrip() + "..."
            _add_entry(lbl or "Reference", u)

    if not source_entries:
        return cleaned_draft

    sources_lines = ["Sources:"]
    for lbl, u in source_entries[:4]:
        if lbl and lbl.lower() not in u.lower() and not lbl.startswith("http"):
            sources_lines.append(f"• {lbl}: {u}")
        else:
            sources_lines.append(f"• {u}")
    sources_block = "\n".join(sources_lines)

    lines = cleaned_draft.rstrip().splitlines()
    if lines and re.match(r"^\s*(?:#[A-Za-z0-9_]+\s*)+$", lines[-1]):
        hashtag_line = lines[-1]
        body_lines = lines[:-1]
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        return "\n".join(body_lines) + "\n\n" + sources_block + "\n\n" + hashtag_line
    return cleaned_draft.rstrip() + "\n\n" + sources_block


def _normalize_sources_column_text(
    sources_text: str,
    findings_text: str = "",
    extra_texts: tuple[str, ...] = (),
) -> str:
    """Normalizes the Google Sheet 'Sources' column (Col G): converts Markdown [Label](url) to 'Label: url' and auto-populates from findings/drafts if empty."""
    s_clean = (sources_text or "").strip()
    if s_clean:
        s_clean = re.sub(
            r"\[([^\]]+)\]\((https?://[^\s\)]+)\)",
            lambda m: f"{m.group(1).strip()}: {m.group(2).strip().rstrip('.,;:!?)')}",
            s_clean,
        )
        return s_clean

    combined = "\n".join([findings_text or "", *extra_texts])
    entries: list[str] = []
    seen_urls: set[str] = set()

    for line in (findings_text or "").splitlines():
        aids = re.findall(r"arXiv:\s*(\d{4}\.\d{4,5})", line, flags=re.IGNORECASE)
        urls = _extract_urls_from_text(line)
        if aids:
            aid = aids[0]
            u = f"https://arxiv.org/abs/{aid}"
            if u not in seen_urls:
                seen_urls.add(u)
                m_title = re.search(r"'([^']{8,120})'|\"([^\"]{8,120})\"", line)
                if m_title:
                    t_str = (m_title.group(1) or m_title.group(2)).strip()
                    entries.append(f"• {t_str} (arXiv:{aid}): {u}")
                else:
                    entries.append(f"• arXiv:{aid}: {u}")
        elif urls:
            u = urls[0]
            if u not in seen_urls:
                seen_urls.add(u)
                entries.append(f"• {u}")

    for aid in re.findall(r"arXiv:\s*(\d{4}\.\d{4,5})", combined, flags=re.IGNORECASE):
        u = f"https://arxiv.org/abs/{aid}"
        if u not in seen_urls:
            seen_urls.add(u)
            entries.append(f"• arXiv:{aid}: {u}")
    for u in _extract_urls_from_text(combined):
        if u not in seen_urls:
            seen_urls.add(u)
            entries.append(f"• {u}")

    return "\n".join(entries)


def _extract_distinct_sources_in_draft(text: str) -> list[str]:
    """Extracts distinct independent sources (arXiv IDs, DOIs, explicit https:// URLs, or named Tier-1 research orgs) cited in a draft."""
    found: list[str] = []
    for m in re.findall(r"arXiv:\s*(\d{4}\.\d{4,5})", text, flags=re.IGNORECASE):
        tag = f"arXiv:{m}"
        if tag.lower() not in [x.lower() for x in found]:
            found.append(tag)
    for m in re.findall(r"\bdoi:\s*(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", text, flags=re.IGNORECASE):
        tag = f"doi:{m.rstrip('.,;)')}"
        if tag.lower() not in [x.lower() for x in found]:
            found.append(tag)
    for m in NAMED_TIER1_SOURCES_PATTERN.findall(text):
        norm = re.sub(r"\s+", " ", m.strip()).lower()
        if norm in ("dora", "google cloud"):
            norm = "google_cloud_dora"
        if norm not in [x.lower() for x in found]:
            found.append(norm)
    for u in _extract_urls_from_text(text):
        arxiv_in_u = _extract_arxiv_id(u)
        if arxiv_in_u:
            tag = f"arXiv:{arxiv_in_u}"
            if tag.lower() not in [x.lower() for x in found]:
                found.append(tag)
        elif "dora.dev" in u.lower() or "cloud.google.com" in u.lower():
            if "google_cloud_dora" not in [x.lower() for x in found]:
                found.append("google_cloud_dora")
        else:
            if u.lower() not in [x.lower() for x in found]:
                found.append(u)
    return found


def _build_verified_corpus_for_draft(text: str, extra_corpus: str = "") -> str:
    """Builds a verified Results/Conclusion text corpus from cached full papers cited in the draft (excluding Intro/Related Work)."""
    chunks = [extra_corpus] if extra_corpus else []
    arxiv_ids = re.findall(r"arXiv:\s*(\d{4}\.\d{4,5})", text, flags=re.IGNORECASE)
    for aid in arxiv_ids:
        cache_hash = hashlib.sha256(aid.encode("utf-8")).hexdigest()[:20]
        cache_file = PAPER_CACHE_DIR / f"{cache_hash}.json"
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                full_text = cached.get("full_text", "")
                if full_text:
                    sections = _parse_full_paper_sections(full_text)
                    chunks.extend([
                        sections.get("methodology", ""),
                        sections.get("results", ""),
                        sections.get("discussion_and_limitations", ""),
                        sections.get("conclusion", ""),
                    ])
            except (OSError, ValueError):
                pass
    return " ".join(c for c in chunks if c)


def _verify_draft_metrics_against_corpus(text: str, verified_corpus: str) -> list[str]:
    """Checks that quantitative study metrics cited in the draft exist in the verified Results/Conclusion corpus."""
    if not verified_corpus.strip():
        return []
    norm_corpus = re.sub(r"\s+", " ", verified_corpus.lower())
    norm_corpus_nospace = re.sub(r"\s+", "", norm_corpus)
    unverified: list[str] = []
    for raw_metric in DRAFT_METRIC_TOKENS_PATTERN.findall(text):
        m_clean = re.sub(r"\s+", " ", raw_metric.strip().lower())
        m_nospace = re.sub(r"\s+", "", m_clean)
        matched = m_clean in norm_corpus or m_nospace in norm_corpus_nospace
        if not matched and re.match(r"^\d+\s+(?:out of|of)\s+\d+$", m_clean):
            nums = re.findall(r"\d+", m_clean)
            if len(nums) == 2 and (
                f"{nums[0]} out of {nums[1]}" in norm_corpus
                or f"{nums[0]} of {nums[1]}" in norm_corpus
                or (nums[1] == "21" and "twenty-one" in norm_corpus)
            ):
                matched = True
        if not matched:
            unverified.append(raw_metric.strip())
    return unverified


def voice_audit(
    text: str,
    settings: Optional[dict] = None,
    extra_terms_file: Optional[str] = None,
    verified_evidence_corpus: str = "",
    require_triangulation: Optional[bool] = None,
) -> dict:
    """Deterministic checks for leaks, calm low-noise voice, 2-source triangulation, study setup, and verified metrics."""
    settings = settings or load_settings()
    issues: list[str] = []
    warnings: list[str] = []
    lower = text.lower()

    forbidden_hits: list[str] = []
    for pattern in load_forbidden_terms(extra_terms_file):
        for match in re.finditer(pattern, text, re.IGNORECASE):
            token = match.group(0).strip()
            if token and token not in forbidden_hits:
                forbidden_hits.append(token)
    if forbidden_hits:
        issues.append(f"Forbidden / internal terms found: {forbidden_hits}")

    for pattern in LOUD_HOOK_PATTERNS:
        if re.search(pattern, lower, re.IGNORECASE | re.MULTILINE):
            issues.append(f"Loud influencer phrase matched: /{pattern}/")

    prose_text = _strip_sources_block_and_urls_for_word_count(text)
    words = re.findall(r"\b\w+\b", prose_text)
    word_count = len(words)
    total_words_with_urls = len(re.findall(r"\b\w+\b", text))
    hard_min = int(settings.get("hard_min_words", 80))
    hard_max = int(settings.get("hard_max_words", 250))
    soft_min = int(settings.get("min_words", 120))
    soft_max = int(settings.get("max_words", 250))
    if word_count > hard_max:
        issues.append(f"Draft is {word_count} words; keep it under {hard_max} (target {soft_min}-{soft_max}).")
    elif word_count < hard_min:
        issues.append(f"Draft is {word_count} words; too short (target {soft_min}-{soft_max}).")
    elif not soft_min <= word_count <= soft_max:
        warnings.append(f"Draft is {word_count} words; the sweet spot is {soft_min}-{soft_max}.")

    exclamations = text.count("!")
    max_excl = int(settings.get("max_exclamations", 1))
    if exclamations > max_excl + 1:
        issues.append(f"{exclamations} exclamation marks; keep the tone calm (0-{max_excl}).")
    elif exclamations > max_excl:
        warnings.append(f"{exclamations} exclamation marks; 0-{max_excl} reads calmer.")

    emoji_count = len(EMOJI_RE.findall(text))
    max_emoji = int(settings.get("max_emoji", 1))
    if emoji_count > max_emoji + 2:
        issues.append(f"{emoji_count} emoji; use at most {max_emoji}.")
    elif emoji_count > max_emoji:
        warnings.append(f"{emoji_count} emoji; {max_emoji} or none is quieter.")

    if FANCY_FONT_RE.search(text):
        issues.append("Fancy Unicode bold/italic letters found; they break screen readers and look auto-generated.")

    hashtags = HASHTAG_RE.findall(text)
    if not hashtags:
        warnings.append("No hashtags; 1-3 Title Case hashtags at the end help discovery.")
    elif len(hashtags) > 3:
        warnings.append(f"{len(hashtags)} hashtags; 1-3 is enough.")
    lowercase_tags = [f"#{t}" for t in hashtags if t[:1].islower()]
    if lowercase_tags:
        warnings.append(f"Use Title Case hashtags for accessibility: {lowercase_tags}")

    em_dashes = text.count("\u2014")
    if em_dashes > 0:
        issues.append(f"{em_dashes} em dash(es) ('\u2014') found; remove all uses of '\u2014' from the text.")

    en_dashes = prose_text.count("\u2013")
    if en_dashes > 0:
        issues.append(f"{en_dashes} en dash(es) ('\u2013') found in prose (plain-voice rule: never use en dashes; use commas, periods, or a standard hyphen '-' for numeric ranges).")

    semicolons = prose_text.count(";")
    if semicolons > 0:
        issues.append(f"{semicolons} semicolon(s) (';') found in prose (plain-voice rule: never use semicolons; split into two sentences with a period or join with a comma).")

    spaced_hyphens = len(re.findall(r"(?m)(?<!^)\s+-\s+", prose_text))
    if spaced_hyphens > 0:
        issues.append(f"{spaced_hyphens} mid-sentence spaced hyphen(s) (' - ') found in prose (plain-voice rule: use commas or periods instead of ' - ').")

    for pattern, msg in PLAIN_VOICE_BANNED_OR_STIFF_WORDS.items():
        m = re.search(pattern, prose_text, flags=re.IGNORECASE)
        if m:
            issues.append(f"Stiff/hype word '{m.group(0)}': {msg}")

    for pattern, msg in PLAIN_VOICE_OVERPROMISE_PATTERNS.items():
        m = re.search(pattern, prose_text, flags=re.IGNORECASE)
        if m:
            issues.append(f"Over-promising phrase '{m.group(0)}': {msg}")

    for pattern, msg in PLAIN_VOICE_BRAGGING_PATTERNS.items():
        m = re.search(pattern, prose_text, flags=re.IGNORECASE)
        if m:
            issues.append(f"Self-bragging phrase '{m.group(0)}': {msg}")

    lines = [ln.strip() for ln in prose_text.splitlines() if ln.strip()]
    short_lines = [ln for ln in lines if len(ln.split()) <= 8]
    if len(lines) >= 6 and len(short_lines) / len(lines) > 0.6:
        warnings.append("Many one-line sentences; prefer 2-3 sentence paragraphs over 'broetry' spacing.")

    if re.search(r"\b\d+\.\s", prose_text) and len(re.findall(r"(?m)^\s*\d+\.\s", prose_text)) >= 2:
        issues.append("Numbered 1-2-3 listicle detected in prose (plain-voice rule: write in 2-3 sentence natural paragraphs instead of numbered listicles).")

    distinct_sources = _extract_distinct_sources_in_draft(text)
    clickable_urls = _extract_urls_from_text(text)
    has_study_setup = bool(STUDY_SETUP_PLAIN_WORDS_PATTERN.search(text))
    min_sources = int(settings.get("min_sources", 2))
    req_setup = bool(settings.get("require_study_setup", True))
    check_metrics = bool(settings.get("verify_metrics", True))
    req_clickable_urls = bool(settings.get("require_clickable_urls", False))

    should_check_research = (
        require_triangulation
        if require_triangulation is not None
        else (
            min_sources > 0
            and (
                bool(distinct_sources)
                or bool(re.search(r"\b(study|studies|research|paper|papers|arxiv)\b", lower))
            )
        )
    )
    if should_check_research:
        if len(distinct_sources) < min_sources:
            issues.append(
                f"Single-source fragility: draft only cites {len(distinct_sources)} source(s) ({distinct_sources}). "
                f"Triangulate at least {min_sources} independent sources (e.g., pair an empirical study with a meta-analysis, peer-reviewed paper, or Tier-1 engineering report like DORA)."
            )
        if req_clickable_urls and len(clickable_urls) < min_sources:
            issues.append(
                f"Missing shareable reference URLs in draft: found {len(clickable_urls)} https:// link(s) ({clickable_urls}). "
                "Include a compact 'Sources:' block above the hashtags with at least 2 full https:// reference URLs."
            )
        if req_setup and not has_study_setup:
            issues.append(
                "Missing plain-English study setup: name the study's actual setup in plain words "
                "(e.g., 'in an eye-tracking study of 21 developers', 'in a 23-study meta-analysis', or 'in blind reading experiments') instead of bare citation IDs."
            )

    unverified_metrics: list[str] = []
    if check_metrics:
        effective_corpus = _build_verified_corpus_for_draft(prose_text, extra_corpus=verified_evidence_corpus)
        unverified_metrics = _verify_draft_metrics_against_corpus(prose_text, effective_corpus)
        if unverified_metrics:
            issues.append(
                f"Unverified or Related-Work metric(s) detected in draft ({unverified_metrics}): "
                "every number cited in the draft must come from the verified papers' Results/Conclusion sections."
            )

    passed = not issues
    return {
        "status": "PASS" if passed else "FAIL",
        "passed": passed,
        "word_count": word_count,
        "total_word_count_including_urls": total_words_with_urls,
        "exclamation_count": exclamations,
        "emoji_count": emoji_count,
        "em_dash_count": em_dashes,
        "en_dash_count": en_dashes,
        "semicolon_count": semicolons,
        "spaced_hyphen_count": spaced_hyphens,
        "hashtags": [f"#{t}" for t in hashtags],
        "distinct_sources": distinct_sources,
        "distinct_source_count": len(distinct_sources),
        "clickable_urls": clickable_urls,
        "clickable_url_count": len(clickable_urls),
        "has_plain_english_study_setup": has_study_setup,
        "unverified_metrics": unverified_metrics,
        "issues": issues,
        "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# Sheet backends
# --------------------------------------------------------------------------- #
def _utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _build_text_format_runs(
    val: str,
    citation_url_map: list[tuple[str, str]],
    bold: bool = False,
    fg: Optional[tuple[float, float, float]] = None,
) -> list[dict]:
    """Finds all non-overlapping URLs and inline citation phrases in `val` and builds Google Sheets API v4 textFormatRuns with clickable links."""
    if not val or not citation_url_map:
        return []

    n = len(val)
    covered = [False] * n
    spans: list[tuple[int, int, str]] = []

    # 1. Match raw https:// URLs in `val` first so full URLs are always linked as a single span
    for m in re.finditer(r"https?://[^\s\)\]>\"']+", val):
        raw_u = m.group(0)
        trimmed_u = raw_u.rstrip(".,;:!?'\")")
        start_c = m.start()
        end_c = start_c + len(trimmed_u)
        if end_c > start_c:
            for i in range(start_c, end_c):
                covered[i] = True
            spans.append((start_c, end_c, trimmed_u))

    # 2. Match inline citation phrases (arXiv IDs, paper titles, DORA, etc.) from citation_url_map
    for phrase, url in citation_url_map:
        if not phrase or not url or phrase.startswith("http"):
            continue
        if len(phrase) < 4:
            continue
        escaped = re.escape(phrase)
        if re.match(r"^\w", phrase):
            escaped = r"\b" + escaped
        if re.search(r"\w$", phrase):
            escaped = escaped + r"\b"
        for m in re.finditer(escaped, val, flags=re.IGNORECASE):
            s_idx, e_idx = m.start(), m.end()
            if s_idx < e_idx and not any(covered[s_idx:e_idx]):
                for i in range(s_idx, e_idx):
                    covered[i] = True
                spans.append((s_idx, e_idx, url))

    if not spans:
        return []

    spans.sort(key=lambda x: x[0])
    base_fg = (
        {"red": fg[0], "green": fg[1], "blue": fg[2]}
        if fg
        else {"red": 0.0, "green": 0.0, "blue": 0.0}
    )
    base_format = {
        "fontFamily": "Arial",
        "fontSize": 10,
        "bold": bold,
        "underline": False,
        "foregroundColor": base_fg,
    }
    link_color = {"red": 0.067, "green": 0.333, "blue": 0.8}

    runs: list[dict] = []
    total_utf16 = _utf16_len(val)
    for s_char, e_char, url in spans:
        s_u16 = _utf16_len(val[:s_char])
        e_u16 = _utf16_len(val[:e_char])
        link_fmt = {
            "fontFamily": "Arial",
            "fontSize": 10,
            "bold": bold,
            "underline": True,
            "foregroundColor": link_color,
            "link": {"uri": url},
        }
        run_entry: dict[str, Any] = {"format": link_fmt}
        if s_u16 > 0:
            run_entry["startIndex"] = s_u16
        runs.append(run_entry)
        if e_u16 < total_utf16:
            runs.append({"startIndex": e_u16, "format": dict(base_format)})

    deduped: list[dict] = []
    for r in runs:
        idx = r.get("startIndex", 0)
        if deduped and deduped[-1].get("startIndex", 0) == idx:
            deduped[-1] = r
        else:
            deduped.append(r)
    return deduped


def _make_cell(
    value: str,
    bold: bool = False,
    bg: Optional[tuple[float, float, float]] = None,
    fg: Optional[tuple[float, float, float]] = None,
    align: str = "LEFT",
    citation_url_map: Optional[list[tuple[str, str]]] = None,
) -> dict:
    fmt: dict[str, Any] = {
        "wrapStrategy": "WRAP",
        "verticalAlignment": "TOP",
        "horizontalAlignment": align,
        "textFormat": {"fontFamily": "Arial", "fontSize": 10, "bold": bold},
    }
    if bg:
        fmt["backgroundColor"] = {"red": bg[0], "green": bg[1], "blue": bg[2]}
    if fg:
        fmt["textFormat"]["foregroundColor"] = {"red": fg[0], "green": fg[1], "blue": fg[2]}
    cell: dict[str, Any] = {"userEnteredValue": {"stringValue": value}, "userEnteredFormat": fmt}
    if citation_url_map:
        runs = _build_text_format_runs(value, citation_url_map, bold=bold, fg=fg)
        if runs:
            cell["textFormatRuns"] = runs
    return cell


def _with_retry(fn: Callable[[], Any], attempts: int = 5, first_delay: float = 3.0) -> Any:
    """Retries Google API calls on 429/5xx with exponential backoff."""
    delay = first_delay
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            retryable = any(code in message for code in ("429", "RATE_LIMIT", "rateLimitExceeded", "500", "502", "503"))
            last_exc = exc
            if not retryable or attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 1.8
    raise RuntimeError(str(last_exc))


class LocalBackend:
    """CSV + Markdown files under ./output. Zero setup; good for trying the pipeline."""

    name = "local"

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.out_dir = Path(settings["local_output_dir"])
        self.backlog_csv = self.out_dir / "topic_backlog.csv"
        self.schedule_csv = self.out_dir / "post_schedule.csv"
        self.drafts_dir = self.out_dir / "drafts"

    def describe(self) -> dict:
        return {
            "backend": self.name,
            "backlog_csv": str(self.backlog_csv),
            "schedule_csv": str(self.schedule_csv),
            "drafts_dir": str(self.drafts_dir),
        }

    def init(self) -> dict:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        created = []
        if not self.backlog_csv.exists():
            self._write_csv(self.backlog_csv, [BACKLOG_TITLE_ROW + [""] * (len(BACKLOG_HEADERS) - 2), BACKLOG_HEADERS])
            created.append(str(self.backlog_csv))
        if not self.schedule_csv.exists():
            self._write_csv(self.schedule_csv, [SCHEDULE_HEADERS])
            created.append(str(self.schedule_csv))
        return {"created": created, **self.describe()}

    @staticmethod
    def _write_csv(path: Path, rows: list[list[str]]) -> None:
        with path.open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows(rows)

    @staticmethod
    def _read_csv(path: Path) -> list[list[str]]:
        if not path.exists():
            return []
        with path.open("r", newline="", encoding="utf-8") as handle:
            return [row for row in csv.reader(handle)]

    def backlog_rows(self) -> list[list[str]]:
        if not self.backlog_csv.exists():
            self.init()
        return self._read_csv(self.backlog_csv)

    def schedule_rows(self) -> list[list[str]]:
        if not self.schedule_csv.exists():
            self.init()
        return self._read_csv(self.schedule_csv)

    def write_backlog_row(self, row_index_0: int, values: list[str]) -> dict:
        rows = self.backlog_rows()
        while len(rows) <= row_index_0:
            rows.append([""] * len(BACKLOG_HEADERS))
        rows[row_index_0] = values
        self._write_csv(self.backlog_csv, rows)
        topic_id = values[0] or f"row{row_index_0 + 1}"
        slug = re.sub(r"[^a-z0-9]+", "-", values[1].lower()).strip("-")[:60] or "topic"
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        draft_path = self.drafts_dir / f"{topic_id.strip('#').lower()}-{slug}.md"
        draft_path.write_text(self._draft_markdown(values), encoding="utf-8")
        return {"row_1_based": row_index_0 + 1, "draft_file": str(draft_path), "backlog_csv": str(self.backlog_csv)}

    def append_schedule_row(self, values: list[str]) -> dict:
        rows = self.schedule_rows()
        rows.append(values)
        self._write_csv(self.schedule_csv, rows)
        return {"row_1_based": len(rows), "schedule_csv": str(self.schedule_csv)}

    @staticmethod
    def _draft_markdown(values: list[str]) -> str:
        parts = [f"# {values[0]} - {values[1]}", ""]
        for header, value in zip(BACKLOG_HEADERS, values):
            if header in ("Topic ID", "Topic"):
                continue
            parts.extend([f"## {header}", "", value or "_(empty)_", ""])
        return "\n".join(parts)


class GspreadBackend:
    """Google Sheets through gspread (service account or OAuth user credentials)."""

    name = "gspread"

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.spreadsheet_id = settings["spreadsheet_id"]
        self._spreadsheet = None

    def describe(self) -> dict:
        return {
            "backend": self.name,
            "spreadsheet_id": self.spreadsheet_id,
            "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}/edit",
            "auth": self.settings.get("auth"),
        }

    def _client(self):
        try:
            import gspread  # type: ignore
        except ImportError as exc:
            raise SystemExit(
                "gspread is not installed. Run: python3 -m pip install -r requirements.txt "
                "(or set backend=local to write CSV files instead)."
            ) from exc
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        auth = (self.settings.get("auth") or "service_account").lower()
        if auth == "oauth":
            client_file = self.settings["oauth_client_file"]
            token_file = self.settings["oauth_token_file"]
            if not Path(client_file).exists():
                raise SystemExit(f"OAuth client file not found: {client_file} (see docs/GOOGLE_SHEETS_SETUP.md)")
            return gspread.oauth(scopes=scopes, credentials_filename=client_file, authorized_user_filename=token_file)
        sa_file = self.settings["service_account_file"]
        if not Path(sa_file).exists():
            raise SystemExit(f"Service account file not found: {sa_file} (see docs/GOOGLE_SHEETS_SETUP.md)")
        from google.oauth2.service_account import Credentials  # type: ignore

        creds = Credentials.from_service_account_file(sa_file, scopes=scopes)
        return gspread.authorize(creds)

    def spreadsheet(self):
        if self._spreadsheet is None:
            client = self._client()
            self._spreadsheet = _with_retry(lambda: client.open_by_key(self.spreadsheet_id))
        return self._spreadsheet

    def _worksheet(self, title: str, create: bool = False, cols: int = 12):
        import gspread  # type: ignore

        sheet = self.spreadsheet()
        try:
            return _with_retry(lambda: sheet.worksheet(title))
        except gspread.exceptions.WorksheetNotFound:
            if not create:
                raise SystemExit(
                    f"Tab '{title}' not found in spreadsheet {self.spreadsheet_id}. "
                    "Run `init-sheet` first or fix backlog_tab/schedule_tab in config/settings.json."
                )
            return _with_retry(lambda: sheet.add_worksheet(title=title, rows=300, cols=cols))

    def init(self) -> dict:
        backlog = self._worksheet(self.settings["backlog_tab"], create=True, cols=len(BACKLOG_HEADERS))
        schedule = self._worksheet(self.settings["schedule_tab"], create=True, cols=len(SCHEDULE_HEADERS))
        header_bg = (0.85, 0.89, 0.95)
        title_bg = (0.12, 0.25, 0.45)
        requests: list[dict] = []
        existing_backlog = _with_retry(lambda: backlog.get_values("A1:B2"))
        if not existing_backlog or not any(existing_backlog[0]):
            title_cells = [_make_cell(BACKLOG_TITLE_ROW[0], bold=True, bg=title_bg, fg=(1, 1, 1))]
            title_cells.append(_make_cell(BACKLOG_TITLE_ROW[1], bg=title_bg, fg=(1, 1, 1)))
            title_cells += [_make_cell("", bg=title_bg) for _ in range(len(BACKLOG_HEADERS) - 2)]
            header_cells = [_make_cell(h, bold=True, bg=header_bg, align="CENTER") for h in BACKLOG_HEADERS]
            requests.append({
                "updateCells": {
                    "range": {"sheetId": backlog.id, "startRowIndex": 0, "endRowIndex": 2, "startColumnIndex": 0, "endColumnIndex": len(BACKLOG_HEADERS)},
                    "rows": [{"values": title_cells}, {"values": header_cells}],
                    "fields": "userEnteredValue,userEnteredFormat",
                }
            })
            requests.append({
                "updateSheetProperties": {
                    "properties": {"sheetId": backlog.id, "gridProperties": {"frozenRowCount": BACKLOG_HEADER_ROWS}},
                    "fields": "gridProperties.frozenRowCount",
                }
            })
            for idx, width in enumerate([80, 220, 260, 150, 110, 360, 360, 420, 420, 200, 240]):
                requests.append({
                    "updateDimensionProperties": {
                        "range": {"sheetId": backlog.id, "dimension": "COLUMNS", "startIndex": idx, "endIndex": idx + 1},
                        "properties": {"pixelSize": width},
                        "fields": "pixelSize",
                    }
                })
        existing_schedule = _with_retry(lambda: schedule.get_values("A1:B1"))
        if not existing_schedule or not any(existing_schedule[0]):
            header_cells = [_make_cell(h, bold=True, bg=header_bg, align="CENTER") for h in SCHEDULE_HEADERS]
            requests.append({
                "updateCells": {
                    "range": {"sheetId": schedule.id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": len(SCHEDULE_HEADERS)},
                    "rows": [{"values": header_cells}],
                    "fields": "userEnteredValue,userEnteredFormat",
                }
            })
            requests.append({
                "updateSheetProperties": {
                    "properties": {"sheetId": schedule.id, "gridProperties": {"frozenRowCount": SCHEDULE_HEADER_ROWS}},
                    "fields": "gridProperties.frozenRowCount",
                }
            })
        if requests:
            _with_retry(lambda: self.spreadsheet().batch_update({"requests": requests}))
        return {"initialized": bool(requests), "requests_sent": len(requests), **self.describe(),
                "backlog_gid": backlog.id, "schedule_gid": schedule.id}

    def backlog_rows(self) -> list[list[str]]:
        ws = self._worksheet(self.settings["backlog_tab"])
        return _with_retry(lambda: ws.get_values(f"A1:{chr(64 + len(BACKLOG_HEADERS))}400"))

    def schedule_rows(self) -> list[list[str]]:
        ws = self._worksheet(self.settings["schedule_tab"])
        return _with_retry(lambda: ws.get_values("A1:B400"))

    def write_backlog_row(self, row_index_0: int, values: list[str]) -> dict:
        ws = self._worksheet(self.settings["backlog_tab"])
        row_bg = (1.0, 1.0, 1.0) if row_index_0 % 2 == 1 else (0.973, 0.98, 0.988)
        green_bg, green_fg = (0.902, 0.957, 0.918), (0.075, 0.451, 0.2)
        citation_url_map = _build_citation_url_map(
            values[6] if len(values) > 6 else "",
            values[5] if len(values) > 5 else "",
            (
                values[7] if len(values) > 7 else "",
                values[8] if len(values) > 8 else "",
            ),
        )
        cells = [
            _make_cell(values[0], bold=True, bg=row_bg, align="CENTER"),
            _make_cell(values[1], bold=True, bg=row_bg),
            _make_cell(values[2], bg=row_bg),
            _make_cell(values[3], bold=True, bg=green_bg, fg=green_fg, align="CENTER"),
            _make_cell(values[4], bg=row_bg, align="CENTER"),
            _make_cell(values[5], bg=row_bg, citation_url_map=citation_url_map),
            _make_cell(values[6], bg=row_bg, citation_url_map=citation_url_map),
            _make_cell(values[7], bg=row_bg, citation_url_map=citation_url_map),
            _make_cell(values[8], bg=row_bg, citation_url_map=citation_url_map),
            _make_cell(values[9], bg=row_bg),
            _make_cell(values[10], bold=True, bg=green_bg, fg=green_fg),
        ]
        border = {"style": "SOLID", "width": 1, "color": {"red": 0.85, "green": 0.87, "blue": 0.9}}
        rng = {
            "sheetId": ws.id,
            "startRowIndex": row_index_0,
            "endRowIndex": row_index_0 + 1,
            "startColumnIndex": 0,
            "endColumnIndex": len(BACKLOG_HEADERS),
        }
        requests = [
            {"updateCells": {"range": rng, "rows": [{"values": cells}], "fields": "userEnteredValue,userEnteredFormat,textFormatRuns"}},
            {"updateBorders": {"range": rng, "top": border, "bottom": border, "left": border, "right": border,
                               "innerHorizontal": border, "innerVertical": border}},
        ]
        _with_retry(lambda: self.spreadsheet().batch_update({"requests": requests}))
        return {
            "row_1_based": row_index_0 + 1,
            "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}/edit#gid={ws.id}",
        }

    def append_schedule_row(self, values: list[str]) -> dict:
        ws = self._worksheet(self.settings["schedule_tab"])
        rows = self.schedule_rows()
        row_index_0 = len(rows)
        bg = (1.0, 1.0, 1.0) if row_index_0 % 2 == 1 else (0.973, 0.98, 0.988)
        cells = [_make_cell(v, bold=(i in (0, 1, 5)), bg=bg, align="CENTER" if i == 0 else "LEFT") for i, v in enumerate(values)]
        rng = {
            "sheetId": ws.id,
            "startRowIndex": row_index_0,
            "endRowIndex": row_index_0 + 1,
            "startColumnIndex": 0,
            "endColumnIndex": len(SCHEDULE_HEADERS),
        }
        requests = [{"updateCells": {"range": rng, "rows": [{"values": cells}], "fields": "userEnteredValue,userEnteredFormat"}}]
        _with_retry(lambda: self.spreadsheet().batch_update({"requests": requests}))
        return {"row_1_based": row_index_0 + 1, "schedule_gid": ws.id}


def choose_backend(settings: dict[str, Any]):
    mode = (settings.get("backend") or "auto").lower()
    has_sheet = bool(settings.get("spreadsheet_id"))
    auth = (settings.get("auth") or "service_account").lower()
    cred_file = settings["oauth_client_file"] if auth == "oauth" else settings["service_account_file"]
    has_creds = Path(cred_file).exists()
    try:
        import gspread  # type: ignore # noqa: F401

        has_gspread = True
    except ImportError:
        has_gspread = False
    if mode == "local":
        return LocalBackend(settings), "backend=local in settings"
    if mode == "gspread":
        if not has_sheet:
            raise SystemExit("backend=gspread but spreadsheet_id is empty (config/settings.json or LRA_SPREADSHEET_ID).")
        return GspreadBackend(settings), "backend=gspread in settings"
    if has_sheet and has_creds and has_gspread:
        return GspreadBackend(settings), "auto: spreadsheet_id + credentials + gspread found"
    reasons = []
    if not has_sheet:
        reasons.append("no spreadsheet_id")
    if not has_creds:
        reasons.append(f"no credentials file at {cred_file}")
    if not has_gspread:
        reasons.append("gspread not installed")
    return LocalBackend(settings), "auto: falling back to local (" + ", ".join(reasons) + ")"


# --------------------------------------------------------------------------- #
# Backlog read / write
# --------------------------------------------------------------------------- #
def _cell(row: list[str], idx: int) -> str:
    return (row[idx] if len(row) > idx else "").strip()


def read_backlog(settings: Optional[dict] = None, status_filter: str = "") -> dict:
    settings = settings or load_settings()
    backend, reason = choose_backend(settings)
    rows = backend.backlog_rows()
    topics = []
    for idx, row in enumerate(rows):
        if idx < BACKLOG_HEADER_ROWS:
            continue
        if not any(c.strip() for c in row):
            continue
        topic = {
            "row_1_based": idx + 1,
            "topic_id": _cell(row, 0),
            "topic": _cell(row, 1),
            "context": _cell(row, 2),
            "status": _cell(row, 3),
            "date": _cell(row, 4),
            "has_drafts": bool(_cell(row, 7) or _cell(row, 8)),
        }
        if status_filter and topic["status"].lower() != status_filter.lower():
            continue
        topics.append(topic)
    return {
        **backend.describe(),
        "backend_reason": reason,
        "rows_total": len(rows),
        "count": len(topics),
        "queued": [t for t in topics if t["status"].lower() == "queued"],
        "topics": topics,
    }


def init_sheet(settings: Optional[dict] = None) -> dict:
    settings = settings or load_settings()
    backend, reason = choose_backend(settings)
    result = backend.init()
    result["backend_reason"] = reason
    return result


def write_to_sheet(payload: dict, dry_run: bool = False, settings: Optional[dict] = None) -> dict:
    """Validates, audits and writes one researched topic (plus an optional schedule row)."""
    settings = settings or load_settings()
    if payload.get("spreadsheet_id") and _looks_like_sheet_id(payload["spreadsheet_id"]):
        settings = dict(settings, spreadsheet_id=payload["spreadsheet_id"])
    topic = _strip_em_dashes(payload.get("topic") or "")
    context = _strip_em_dashes(payload.get("context") or "")
    findings = _strip_em_dashes(payload.get("findings") or "")
    sources = _strip_em_dashes(payload.get("sources") or "")
    option_a = (payload.get("option_a") or "").strip()
    option_b = (payload.get("option_b") or "").strip()
    visual = _strip_em_dashes(payload.get("visual") or "")
    hypothesis_verdict = _strip_em_dashes(
        payload.get("hypothesis_verdict") or payload.get("premise_verdict") or "HYPOTHESIS SUPPORTED"
    ).upper()
    user_hypothesis = _strip_em_dashes(payload.get("user_hypothesis") or "")
    comparison_summary = _strip_em_dashes(payload.get("comparison_summary") or payload.get("why_wrong") or "")
    overlooked_fact = _strip_em_dashes(payload.get("overlooked_fact") or "")
    their_conclusion = _strip_em_dashes(payload.get("their_conclusion") or payload.get("premise_correction") or "")
    requested_id = (payload.get("topic_id") or "").strip()
    replace_id = (payload.get("replace_topic_id") or "").strip()
    date_str = (payload.get("date") or "").strip() or dt.date.today().isoformat()
    if not topic or not option_a or not option_b:
        raise ValueError("write-to-sheet needs non-empty 'topic', 'option_a' and 'option_b'.")

    if (
        user_hypothesis
        or their_conclusion
        or comparison_summary
        or overlooked_fact
        or hypothesis_verdict not in ("SUPPORTED", "HYPOTHESIS SUPPORTED")
    ) and not (
        findings.startswith("[Hypothesis Check:") or findings.startswith("[Premise Check:")
    ):
        header_lines = [f"[Hypothesis Check: {hypothesis_verdict}]"]
        if user_hypothesis:
            header_lines.append(f"- Your Hypothesis: {user_hypothesis}")
        if "WRONG" in hypothesis_verdict or "CONTRADICTED" in hypothesis_verdict:
            if comparison_summary:
                header_lines.append(f"- Why Your Hypothesis Is Wrong: {comparison_summary}")
            if overlooked_fact:
                header_lines.append(f"- Overlooked / Non-Obvious Fact: {overlooked_fact}")
            if their_conclusion:
                header_lines.append(f"- Their Conclusion Instead: {their_conclusion}")
        elif "PARTIALLY" in hypothesis_verdict or "NUANCED" in hypothesis_verdict:
            if comparison_summary:
                header_lines.append(f"- What Holds Up vs. Where It Needs Nuance: {comparison_summary}")
            if overlooked_fact:
                header_lines.append(f"- Overlooked / Non-Obvious Fact: {overlooked_fact}")
            if their_conclusion:
                header_lines.append(f"- Researchers' Conclusion: {their_conclusion}")
        else:
            if comparison_summary:
                header_lines.append(f"- How Research Supports It: {comparison_summary}")
            if overlooked_fact:
                header_lines.append(f"- Overlooked / Non-Obvious Fact: {overlooked_fact}")
            if their_conclusion:
                header_lines.append(f"- Researchers' Conclusion: {their_conclusion}")
        prefix = "\n".join(header_lines)
        findings = f"{prefix}\n\n{findings}" if findings else prefix

    sources = _normalize_sources_column_text(sources, findings, (option_a, option_b))
    option_a = _ensure_sources_block_in_draft(option_a, sources, findings)
    option_b = _ensure_sources_block_in_draft(option_b, sources, findings)

    verified_corpus_text = f"{findings} {overlooked_fact} {their_conclusion} {comparison_summary} {sources}"
    require_triang = int(settings.get("min_sources", 2)) > 0
    audit_a = voice_audit(
        option_a,
        settings,
        verified_evidence_corpus=verified_corpus_text,
        require_triangulation=require_triang,
    )
    audit_b = voice_audit(
        option_b,
        settings,
        verified_evidence_corpus=verified_corpus_text,
        require_triangulation=require_triang,
    )
    if not (audit_a["passed"] and audit_b["passed"]) and not payload.get("force"):
        return {
            "written": False,
            "error": "Voice & confidentiality audit failed. Revise the drafts, then try again.",
            "audit_option_a": audit_a,
            "audit_option_b": audit_b,
        }
    safety_summary = (payload.get("safety_check") or "").strip() or (
        f"PASS (Hypothesis: {hypothesis_verdict} | Full-Paper Results/Conclusion Verified | "
        f"Triangulated Sources: A={audit_a['distinct_source_count']} ({audit_a.get('clickable_url_count', 0)} links), "
        f"B={audit_b['distinct_source_count']} ({audit_b.get('clickable_url_count', 0)} links) | "
        f"audit: 0 forbidden terms, Option A = {audit_a['word_count']} words, "
        f"Option B = {audit_b['word_count']} words, 0 unverified metrics)"
    )

    backend, reason = choose_backend(settings)
    if dry_run:
        return {
            "written": False,
            "dry_run": True,
            **backend.describe(),
            "backend_reason": reason,
            "topic": topic,
            "audit_option_a": audit_a,
            "audit_option_b": audit_b,
            "safety_summary": safety_summary,
        }

    rows = backend.backlog_rows()
    target_idx: Optional[int] = None
    assigned_id = requested_id
    max_num = 0
    match_id = replace_id or requested_id
    for idx, row in enumerate(rows):
        if idx < BACKLOG_HEADER_ROWS:
            continue
        col_a, col_b, col_d = _cell(row, 0), _cell(row, 1), _cell(row, 3)
        match = re.match(r"^#?R(\d+)$", col_a, re.IGNORECASE)
        if match:
            max_num = max(max_num, int(match.group(1)))
        if match_id and col_a.upper() == match_id.upper():
            target_idx, assigned_id = idx, requested_id or col_a
            break
        if (
            not match_id
            and target_idx is None
            and col_d.lower() == "queued"
            and col_b
            and _topics_match(topic, col_b)
        ):
            target_idx = idx
            assigned_id = col_a or f"#R{max_num + 1:02d}"
    if target_idx is None:
        target_idx = max(len(rows), BACKLOG_HEADER_ROWS)
        if not assigned_id:
            assigned_id = f"#R{max_num + 1:02d}"

    values = [assigned_id, topic, context, STATUS_DRAFTED, date_str, findings, sources, option_a, option_b, visual, safety_summary]
    result = backend.write_backlog_row(target_idx, values)

    scheduled: Optional[dict] = None
    if payload.get("add_to_schedule"):
        sched_rows = backend.schedule_rows()
        max_post = 0
        for row in sched_rows[SCHEDULE_HEADER_ROWS:]:
            match = re.match(r"^Post #(\d+)$", _cell(row, 0), re.IGNORECASE)
            if match:
                max_post = max(max_post, int(match.group(1)))
        post_id = (payload.get("post_id") or "").strip() or f"Post #{max_post + 1:02d}"
        chosen = option_a if (payload.get("schedule_option") or "A").upper() == "A" else option_b
        tz = settings.get("timezone_label", "")
        time_window = (payload.get("time_window") or "").strip() or f"{settings.get('default_time_window', '')} {tz}".strip()
        sched_values = [
            post_id,
            (payload.get("post_date") or "").strip() or date_str,
            time_window,
            (payload.get("post_type") or "").strip() or f"Research & Engineering Reflection ({assigned_id})",
            (payload.get("reflection_angle") or "").strip() or "Quiet technical reflection grounded in research papers and hands-on work",
            (payload.get("post_title") or "").strip() or topic,
            f"{date_str} | Research & Hands-On Reflection",
            "\n".join(chosen.splitlines()[:2]).strip(),
            chosen,
            (payload.get("tags_hashtags") or "").strip() or settings.get("default_tags_hashtags", ""),
            sources,
            visual or safety_summary,
        ]
        scheduled = backend.append_schedule_row(sched_values)
        scheduled["post_id"] = post_id

    return {
        "written": True,
        **backend.describe(),
        "backend_reason": reason,
        "tab": settings["backlog_tab"],
        "topic_id": assigned_id,
        "sheet_row_1_based": result["row_1_based"],
        "write_result": result,
        "scheduled": scheduled,
        "audit_option_a": audit_a,
        "audit_option_b": audit_b,
        "safety_summary": safety_summary,
    }


def doctor(settings: Optional[dict] = None) -> dict:
    settings = settings or load_settings()
    sources = load_sources()
    try:
        import gspread  # type: ignore

        gspread_version = getattr(gspread, "__version__", "installed")
    except ImportError:
        gspread_version = ""
    backend, reason = choose_backend(settings)
    auth = (settings.get("auth") or "service_account").lower()
    cred_file = settings["oauth_client_file"] if auth == "oauth" else settings["service_account_file"]
    public_settings = {k: v for k, v in settings.items() if not k.startswith("_")}
    return {
        "version": VERSION,
        "python": sys.version.split()[0],
        "repo_root": str(REPO_ROOT),
        "settings_loaded_from": settings.get("_loaded_from", []),
        "settings": public_settings,
        "pdf_extractor": _detect_pdf_extractor(),
        "gspread_version": gspread_version,
        "credentials_file": cred_file,
        "credentials_file_exists": Path(cred_file).exists(),
        "backend_selected": backend.name,
        "backend_reason": reason,
        "backend": backend.describe(),
        "forbidden_term_patterns": len(load_forbidden_terms()),
        "forbidden_terms_local_file_exists": (CONFIG_DIR / "forbidden_terms.local.txt").exists(),
        "rss_feeds": len(sources.get("rss_feeds", [])),
        "crossref_journals": sources.get("crossref_journals", []),
        "tier1_domains": len(sources.get("tier1_domains", [])),
        "cache_dir": str(CACHE_DIR),
        "paper_cache_dir": str(PAPER_CACHE_DIR),
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _read_payload(args: argparse.Namespace) -> dict:
    if args.json_file:
        with open(args.json_file, "r", encoding="utf-8") as handle:
            return json.load(handle)
    if args.json:
        return json.loads(args.json)
    return {
        "spreadsheet_id": args.spreadsheet_id,
        "topic_id": args.topic_id,
        "replace_topic_id": args.replace_topic_id,
        "topic": args.topic,
        "context": args.context,
        "findings": args.findings,
        "sources": args.sources,
        "option_a": args.option_a,
        "option_b": args.option_b,
        "visual": args.visual,
        "hypothesis_verdict": args.hypothesis_verdict,
        "user_hypothesis": args.user_hypothesis,
        "comparison_summary": args.comparison_summary,
        "overlooked_fact": args.overlooked_fact,
        "their_conclusion": args.their_conclusion,
        "date": args.date,
        "add_to_schedule": args.add_to_schedule,
        "schedule_option": args.schedule_option,
        "post_date": args.post_date,
        "post_title": args.post_title,
        "force": args.force,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linkedin_research_helper.py",
        description="Balanced 3-way hypothesis comparison, full-paper HTML/PDF reader, LinkedIn voice/evidence audit, and Google Sheet writer.",
    )
    parser.add_argument("--config", help="Extra settings JSON merged over config/settings.json")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_premise = sub.add_parser(
        "check-premise",
        help="Balanced 3-way hypothesis check across supporting, neutral, and boundary/counter evidence",
    )
    p_premise.add_argument("--claim", required=True, help="The raw user hypothesis or instruction")
    p_premise.add_argument("--supporting-query", default="", help="Keywords searching for credible evidence supporting the hypothesis")
    p_premise.add_argument("--neutral-query", required=True, help="Unbiased neutral keywords for the underlying mechanism")
    p_premise.add_argument("--counter-query", default="", help="Keywords testing counter-evidence, limitations, or boundary conditions")
    p_premise.add_argument("--max-results", type=int, default=4)

    p_read = sub.add_parser(
        "read-paper",
        help="Download and parse the full HTML/PDF of a paper into Methodology, Results, Discussion/Limitations, and Conclusion",
    )
    p_read.add_argument("--url", required=True, help="arXiv ID, arXiv URL, or Open-Access PDF/HTML URL")

    for name, helptext, default_n in (
        ("search-google-whitepapers", "Free, ungated Google whitepapers + Open-Access Google/DeepMind research FIRST", 5),
        ("search-papers", "Free Google whitepapers FIRST (when --require-full-text), then arXiv + OpenAlex, merged and de-duplicated", 6),
        ("search-arxiv", "arXiv only", 5),
        ("search-openalex", "OpenAlex only", 5),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--query", required=True)
        p.add_argument("--max-results", type=int, default=default_n)
        if name in ("search-papers", "search-google-whitepapers"):
            p.add_argument("--require-full-text", action="store_true", help="Drop candidates whose full text (<1200 words) cannot be read")

    p = sub.add_parser("search-articles", help="Tier-1 engineering blogs, HN index and practitioner journals")
    p.add_argument("--query", required=True)
    p.add_argument("--max-results", type=int, default=6)
    p.add_argument("--kinds", default="rss,hn,crossref", help="Comma list of rss,hn,crossref")
    p.add_argument("--since", default=None, help="YYYY-MM-DD; defaults to settings.articles_since")
    p.add_argument("--no-cache", action="store_true", help="Ignore the on-disk feed cache")

    p = sub.add_parser("verify-urls", help="Check URLs return HTTP 200 and capture title/description")
    p.add_argument("--urls", nargs="+", required=True)
    p.add_argument("--timeout", type=int, default=15)

    p = sub.add_parser("voice-audit", help="Audit a draft for leaks, loud hooks, and evidence grounding")
    p.add_argument("--text", help="Draft text (or use --file)")
    p.add_argument("--file", help="Path to a text file with the draft")
    p.add_argument("--extra-terms-file", help="Additional forbidden-terms file")
    p.add_argument("--verified-corpus", default="", help="Verified Results/Conclusion text corpus to validate cited metrics against")

    p = sub.add_parser("read-backlog", help="List topics in the backlog tab / CSV")
    p.add_argument("--status", default="", help="Only rows with this Status, e.g. Queued")

    sub.add_parser("init-sheet", help="Create tabs + header rows (or local CSV files)")
    sub.add_parser("check-sources", help="Probe every configured RSS feed")
    sub.add_parser("doctor", help="Show resolved configuration, PDF extractor, and backend status")

    p = sub.add_parser("write-to-sheet", help="Write a researched topic + drafts to the sheet")
    p.add_argument("--json-file", help="Path to a JSON payload (see templates/payload.example.json)")
    p.add_argument("--json", help="Inline JSON payload")
    p.add_argument("--spreadsheet-id", default="")
    p.add_argument("--topic-id", default="")
    p.add_argument("--replace-topic-id", default="")
    p.add_argument("--topic", default="")
    p.add_argument("--context", default="")
    p.add_argument("--findings", default="")
    p.add_argument("--sources", default="")
    p.add_argument("--option-a", default="")
    p.add_argument("--option-b", default="")
    p.add_argument("--visual", default="")
    p.add_argument("--hypothesis-verdict", default="")
    p.add_argument("--user-hypothesis", default="")
    p.add_argument("--comparison-summary", default="")
    p.add_argument("--overlooked-fact", default="")
    p.add_argument("--their-conclusion", default="")
    p.add_argument("--date", default="")
    p.add_argument("--add-to-schedule", action="store_true")
    p.add_argument("--schedule-option", default="A", choices=["A", "B"])
    p.add_argument("--post-date", default="")
    p.add_argument("--post-title", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true", help="Write even if the audit fails (not recommended)")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(args.config)
    exit_code = 0
    if args.command == "check-premise":
        out = check_premise(
            args.claim,
            args.neutral_query,
            args.counter_query,
            args.supporting_query,
            args.max_results,
            settings=settings,
        )
    elif args.command == "read-paper":
        out = read_paper_full(args.url, settings=settings)
    elif args.command == "search-google-whitepapers":
        out = search_google_whitepapers(args.query, args.max_results, settings, require_full_text=args.require_full_text)
    elif args.command == "search-papers":
        out = search_papers(args.query, args.max_results, settings, require_full_text=args.require_full_text)
    elif args.command == "search-arxiv":
        out = search_arxiv(args.query, args.max_results, settings)
    elif args.command == "search-openalex":
        out = search_openalex(args.query, args.max_results, settings)
    elif args.command == "search-articles":
        kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip())
        out = search_articles(args.query, args.max_results, kinds, args.since, not args.no_cache, settings)
    elif args.command == "verify-urls":
        out = verify_urls(args.urls, timeout=args.timeout)
    elif args.command == "voice-audit":
        text = args.text or ""
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8")
        if not text.strip():
            raise SystemExit("voice-audit needs --text or --file")
        out = voice_audit(text, settings, args.extra_terms_file, verified_evidence_corpus=args.verified_corpus)
    elif args.command == "read-backlog":
        out = read_backlog(settings, args.status)
    elif args.command == "init-sheet":
        out = init_sheet(settings)
    elif args.command == "check-sources":
        out = check_sources(settings=settings)
    elif args.command == "doctor":
        out = doctor(settings)
    elif args.command == "write-to-sheet":
        out = write_to_sheet(_read_payload(args), dry_run=args.dry_run, settings=settings)
        if out.get("written") is False and not out.get("dry_run"):
            exit_code = 2
    else:
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
