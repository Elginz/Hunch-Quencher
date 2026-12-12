"""Offline tests for scripts/linkedin_research_helper.py (no network, no Google APIs).

Run from the repository root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import research_engine as h  # noqa: E402  (import after sys.path tweak)

GOOD_DRAFT = """I noticed I say yes to more unfamiliar tasks since I started using AI as a first-pass sounding board. The hardest part of a new domain is rarely the final step, and it is almost always the blank page at the very start.

Empirical studies show this shift happens across fields, not just in software engineering. In a controlled experiment of 402 participants (arXiv:2412.03963) and a 23-study meta-analysis (arXiv:2605.04779), AI assistance significantly boosted creative self-efficacy and task completion rates (g = 0.33), helping novices take on unfamiliar work without getting stuck at the starting line.

The overlooked fact from that 23-study meta-analysis is that long-term skill retention drops to nearly zero (g = 0.01) when people accept AI output passively. AI gives us the confidence to say yes to the first try, and active verification is what turns that attempt into real skill.

#AIEngineering #SoftwareEngineering"""

LOUD_DRAFT = """What happens when you combine AI with developers?! Excited to announce that this is a game-changer!!! 🚀🚀🚀🚀

Let that sink in.

#ai #future"""

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Example Engineering</title>
<item><title>Measuring developer confidence with AI coding assistants</title>
<link>https://example.com/posts/confidence</link>
<pubDate>Tue, 03 Jun 2025 10:00:00 GMT</pubDate>
<description><![CDATA[<p>We ran a study on <b>productivity</b> and self-efficacy.</p>]]></description></item>
<item><title>Kubernetes upgrade notes</title><link>https://example.com/posts/k8s</link>
<pubDate>Mon, 02 Jun 2025 10:00:00 GMT</pubDate><description>cgroup v2</description></item>
<item><title>Old post about AI coding</title><link>https://example.com/posts/old</link>
<pubDate>Mon, 02 Jun 2020 10:00:00 GMT</pubDate><description>AI coding assistants in 2020</description></item>
</channel></rss>"""

ATOM_SAMPLE = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Example</title>
<entry><title>AI pair programming and developer self-efficacy</title>
<link rel="alternate" href="https://atom.example.org/ai-pairing"/>
<published>2025-08-01T00:00:00Z</published>
<summary>Developers report higher confidence when an assistant is available.</summary></entry>
</feed>"""

BROKEN_FEED = b"""<rss><channel><item><title>Broken but useful: AI coding confidence</title>
<link>https://broken.example.org/ai</link><pubDate>Fri, 01 Aug 2025 00:00:00 GMT</pubDate>
<description>Unclosed & invalid XML about developer confidence</description></item></channel>"""

SAMPLE_FULL_PAPER_HTML = """<html><body>
<h1>1. Introduction</h1>
<p>Prior work by Smith et al. claimed a 94% speedup in a different context.</p>
<h2>2. Related Work</h2>
<p>Earlier literature reviews cited 88% in unrelated tasks.</p>
<h2>3. Methodology</h2>
<p>We conducted a controlled eye-tracking study of 34 participants reading social media posts (`n = 34`).</p>
<h2>4. Results</h2>
<p>Our results show that reading cognitive load remained flat across conditions (`p = 0.42`), while attentional load spiked when 68% of readers noticed stylistic AI cues.</p>
<h2>5. Discussion and Limitations</h2>
<p>However, this boundary condition depends on whether the post uses formulaic formatting.</p>
<h2>6. Conclusion</h2>
<p>We conclude that perceived AI authorship, rather than reading difficulty, drives the skip reflex.</p>
<h2>References</h2>
<p>[1] Smith et al. 94% speedup.</p>
</body></html>"""


class TextHelpersTest(unittest.TestCase):
    def test_query_terms_drop_stopwords_and_keep_acronyms(self):
        terms = h._query_terms("How AI has increased one's confidence to say yes to coding")
        self.assertIn("ai", terms)
        self.assertIn("confidence", terms)
        self.assertNotIn("how", terms)
        self.assertNotIn("to", terms)

    def test_term_hits_use_prefix_stemming(self):
        hits = h._term_hits(["confidence", "developer", "ai"], "Developers feel more confident; AI helps")
        self.assertEqual(hits, {"confidence", "developer", "ai"})
        self.assertEqual(h._term_hits(["ai"], "I said hello"), set())

    def test_parse_date_handles_rfc822_and_iso(self):
        self.assertEqual(h._parse_date("Tue, 03 Jun 2025 10:00:00 GMT"), "2025-06-03")
        self.assertEqual(h._parse_date("2025-08-01T00:00:00Z"), "2025-08-01")
        self.assertEqual(h._parse_date("2025-08-01"), "2025-08-01")
        self.assertEqual(h._parse_date(""), "")

    def test_normalize_url_and_dedupe(self):
        a = {"url": "https://www.example.com/post/", "title": "X"}
        b = {"url": "http://example.com/post", "title": "Y"}
        self.assertEqual(h._dedupe_key(a), h._dedupe_key(b))

    def test_clean_text_strips_tags_and_entities(self):
        self.assertEqual(h._clean_text("<p>Hello &amp; <b>world</b></p>"), "Hello & world")


class FullPaperParsingAndPremiseTest(unittest.TestCase):
    def test_parse_full_paper_sections_strips_intro_and_related_work(self):
        structured = h._html_to_structured_text(SAMPLE_FULL_PAPER_HTML)
        sections = h._parse_full_paper_sections(structured)
        self.assertTrue(sections["intro_and_related_work_stripped"])
        self.assertIn("94%", sections["intro_and_related_work_stripped"])
        self.assertNotIn("94%", sections["results"])
        self.assertNotIn("88%", sections["results"])
        self.assertIn("34 participants", sections["methodology"])
        self.assertIn("68%", sections["results"])
        self.assertIn("perceived AI authorship", sections["conclusion"])

    def test_extract_study_setup_and_score_evidence(self):
        setup = h._extract_study_setup(
            "Eye-tracking study of social media reading",
            "We tested 34 participants.",
            "Eye-tracking lab study with 34 participants (n = 34).",
            "Results across 34 participants.",
        )
        self.assertIn("eye-tracking", setup)
        self.assertIn("34 participants", setup)
        meta_paper = {
            "title": "A 23-study meta-analysis of AI programming",
            "study_setup_summary": "meta-analysis / systematic review (23 studies)",
            "venue": "ACM Transactions",
            "cited_by_count": 40,
            "relevance_ratio": 0.8,
            "force_fit_warning": None,
        }
        preprint_paper = {
            "title": "A small preliminary study",
            "study_setup_summary": "empirical study (10 participants)",
            "venue": "arXiv",
            "cited_by_count": 0,
            "relevance_ratio": 0.5,
            "force_fit_warning": None,
        }
        self.assertGreater(h._score_evidence_strength(meta_paper), h._score_evidence_strength(preprint_paper))

    def test_force_fit_warning_flags_out_of_domain_papers(self):
        core_tokens = h._extract_core_tokens("AI coding assistant developer confidence")
        items = [
            {
                "title": "Architectural building design with concrete beams",
                "summary_snippet": "Civil construction study of concrete beams.",
                "authors_conclusion": "Beams held up well.",
                "notable_facts_and_metrics": "50 beams tested.",
            },
            {
                "title": "AI coding assistants and developer confidence in software engineering",
                "summary_snippet": "Software developers using AI coding assistants.",
                "authors_conclusion": "Developers report higher confidence.",
                "notable_facts_and_metrics": "402 participants.",
            },
        ]
        annotated = h._annotate_relevance_and_force_fit(items, core_tokens)
        self.assertIsNone(annotated[0]["force_fit_warning"])
        self.assertIsNotNone(annotated[1]["force_fit_warning"])

    def test_check_premise_classifies_personal_reflection_and_partially_supported(self):
        fake_paper = {
            "title": "AI coding assistants and developer confidence",
            "url": "https://arxiv.org/abs/2412.03963",
            "published": "2025-01-10",
            "venue": "arXiv",
            "cited_by_count": 12,
            "full_text_verified": True,
            "full_text_word_count": 4500,
            "full_text_source_url": "https://arxiv.org/html/2412.03963",
            "study_setup_summary": "controlled / blind experiment (402 participants)",
            "summary_snippet": "AI assistants increase confidence to tackle unfamiliar tasks.",
            "authors_conclusion": "Results show AI assistants significantly increase task completion and confidence, although passive reliance carries a verification risk.",
            "notable_facts_and_metrics": "In 402 participants, confidence increased by 28% while passive reliance required verification.",
            "paper_sections": {
                "methodology_excerpt": "402 participants in a controlled experiment.",
                "results_excerpt": "Confidence increased by 28%.",
                "discussion_and_limitations_excerpt": "Requires verification.",
                "conclusion_excerpt": "Increases confidence.",
                "intro_and_related_work_excluded": True,
            },
        }
        with mock.patch.object(h, "search_google_whitepapers", return_value={"results": []}), mock.patch.object(
            h, "search_papers", return_value={"results": [fake_paper]}
        ), mock.patch.object(h, "search_articles", return_value={"results": []}):
            out = h.check_premise(
                claim="I noticed AI gives us confidence in saying yes to tasks we never tried before",
                neutral_query="AI self-efficacy unfamiliar tasks confidence",
                settings=dict(h.DEFAULT_SETTINGS),
            )
        self.assertEqual(out["input_type"], "personal_reflection")
        self.assertEqual(out["recommended_verdict"], "HYPOTHESIS SUPPORTED")
        self.assertGreaterEqual(len(out["their_conclusions"]), 1)

    def test_check_premise_fair_verdicts_partially_supported_and_wrong(self):
        conditional_paper = {
            "title": "Overthinking and hallucination in reasoning models",
            "url": "https://arxiv.org/abs/2511.04108",
            "published": "2025-11-06",
            "venue": "arXiv",
            "cited_by_count": 15,
            "full_text_verified": True,
            "full_text_word_count": 5200,
            "full_text_source_url": "https://arxiv.org/html/2511.04108",
            "study_setup_summary": "empirical study (13 benchmarks)",
            "summary_snippet": "Reasoning models overthink on simple tasks, although extended reasoning preserves accuracy when grounded.",
            "authors_conclusion": "Results show that while reasoning models waste tokens on simple queries, however extended reasoning unlocks parametric knowledge rather than automatically causing hallucination.",
            "notable_facts_and_metrics": "Multi-question prompting cuts reasoning tokens by 76% without accuracy loss.",
            "paper_sections": {"intro_and_related_work_excluded": True},
        }
        refuting_paper = {
            "title": "Blind evaluation of AI-assisted vs human writing",
            "url": "https://arxiv.org/abs/2510.18075",
            "published": "2025-10-20",
            "venue": "arXiv",
            "cited_by_count": 20,
            "full_text_verified": True,
            "full_text_word_count": 6100,
            "full_text_source_url": "https://arxiv.org/html/2510.18075",
            "study_setup_summary": "controlled / blind experiment (100 participants)",
            "summary_snippet": "Contrary to the claim that AI text is always inferior, blind readers rated AI-assisted writing higher.",
            "authors_conclusion": "Contrary to popular belief, our findings refute the claim that AI text is lower in quality; blind evaluators did not prefer human-only text and rated AI-assisted text comparable in quality.",
            "notable_facts_and_metrics": "Contrary to expectations, blind judges found no significant quality drop.",
            "paper_sections": {"intro_and_related_work_excluded": True},
        }
        with mock.patch.object(h, "search_google_whitepapers", return_value={"results": []}), mock.patch.object(
            h, "search_papers", return_value={"results": [conditional_paper]}
        ), mock.patch.object(h, "search_articles", return_value={"results": []}):
            out_partial = h.check_premise(
                claim="Some complex models tend to overthink, and that may lead to hallucination",
                neutral_query="reasoning models overthinking hallucination test-time compute",
                settings=dict(h.DEFAULT_SETTINGS),
            )
        self.assertEqual(out_partial["input_type"], "factual_claim")
        self.assertEqual(out_partial["recommended_verdict"], "HYPOTHESIS PARTIALLY SUPPORTED")

        with mock.patch.object(h, "search_google_whitepapers", return_value={"results": []}), mock.patch.object(
            h, "search_papers", return_value={"results": [refuting_paper]}
        ), mock.patch.object(h, "search_articles", return_value={"results": []}):
            out_wrong = h.check_premise(
                claim="AI assisted writing is always lower quality than human writing in blind tests",
                neutral_query="AI assisted writing quality blind evaluation human comparison",
                settings=dict(h.DEFAULT_SETTINGS),
            )
        self.assertEqual(out_wrong["recommended_verdict"], "HYPOTHESIS WRONG")

    def test_search_google_whitepapers_returns_curated_free_whitepapers_first(self):
        with mock.patch.object(h, "_http_get_json", return_value={"results": []}):
            out = h.search_google_whitepapers(
                "mlops continuous delivery automation pipelines vertex ai",
                max_results=3,
                settings=dict(h.DEFAULT_SETTINGS),
                require_full_text=False,
            )
        self.assertEqual(out["search_stage"], "1_google_free_whitepapers_first")
        self.assertGreaterEqual(out["count"], 1)
        self.assertTrue(out["results"][0]["is_google_free_whitepaper"])
        self.assertIn("docs.cloud.google.com/architecture/mlops", out["results"][0]["url"])


class FeedParsingTest(unittest.TestCase):
    def test_parse_rss(self):
        items = h._parse_feed(RSS_SAMPLE)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["url"], "https://example.com/posts/confidence")
        self.assertEqual(items[0]["published"], "2025-06-03")
        self.assertIn("self-efficacy", items[0]["summary"])
        self.assertNotIn("<p>", items[0]["summary"])

    def test_parse_atom(self):
        items = h._parse_feed(ATOM_SAMPLE)
        self.assertEqual(items[0]["url"], "https://atom.example.org/ai-pairing")
        self.assertEqual(items[0]["published"], "2025-08-01")

    def test_lenient_parser_recovers_from_broken_xml(self):
        items = h._parse_feed(BROKEN_FEED)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://broken.example.org/ai")
        self.assertEqual(items[0]["published"], "2025-08-01")


class SearchArticlesOfflineTest(unittest.TestCase):
    def setUp(self):
        self.sources = {
            "tier1_domains": ["example.com", "atom.example.org"],
            "article_domains": ["example.com", "atom.example.org"],
            "rss_feeds": [
                {"name": "Example Engineering", "domain": "example.com", "category": "t", "url": "https://example.com/feed"},
                {"name": "Atom Example", "domain": "atom.example.org", "category": "t", "url": "https://atom.example.org/feed"},
            ],
            "crossref_journals": [],
        }
        self.settings = dict(h.DEFAULT_SETTINGS, articles_since="2024-01-01")

    def test_search_articles_matches_relevant_items_only(self):
        def fake_cached_get(url, ttl_seconds, use_cache=True, timeout=15):
            return RSS_SAMPLE if "example.com" in url else ATOM_SAMPLE

        with mock.patch.object(h, "_cached_get", side_effect=fake_cached_get):
            out = h.search_articles(
                "AI coding assistant developer confidence",
                max_results=6,
                kinds=("rss",),
                settings=self.settings,
                sources=self.sources,
            )
        urls = [r["url"] for r in out["results"]]
        self.assertIn("https://example.com/posts/confidence", urls)
        self.assertIn("https://atom.example.org/ai-pairing", urls)
        self.assertNotIn("https://example.com/posts/k8s", urls)  # irrelevant
        self.assertNotIn("https://example.com/posts/old", urls)  # before articles_since
        self.assertEqual(out["source_breakdown"], {"rss": 2})
        self.assertEqual(out["feeds_failed"], [])

    def test_search_articles_reports_failed_feed_without_crashing(self):
        def fake_cached_get(url, ttl_seconds, use_cache=True, timeout=15):
            if "atom" in url:
                raise OSError("boom")
            return RSS_SAMPLE

        with mock.patch.object(h, "_cached_get", side_effect=fake_cached_get):
            out = h.search_articles("developer confidence", kinds=("rss",), settings=self.settings, sources=self.sources)
        self.assertEqual(len(out["feeds_failed"]), 1)
        self.assertEqual(out["feeds_failed"][0]["name"], "Atom Example")
        self.assertGreaterEqual(out["count"], 1)

    def test_hn_results_are_filtered_to_allowlisted_domains(self):
        payload = {
            "hits": [
                {"title": "Good", "url": "https://example.com/a", "created_at": "2025-01-01T00:00:00Z", "points": 50},
                {"title": "Spam", "url": "https://random-seo-blog.net/a", "created_at": "2025-01-01T00:00:00Z", "points": 500},
                {"title": "Too old", "url": "https://example.com/old", "created_at": "2019-01-01T00:00:00Z", "points": 10},
            ]
        }
        with mock.patch.object(h, "_http_get_json", return_value=payload):
            results = h._search_hn("anything", self.sources, "2024-01-01", self.settings)
        self.assertEqual([r["url"] for r in results], ["https://example.com/a"])
        self.assertEqual(results[0]["source_kind"], "hn-index")


class SearchPapersOfflineTest(unittest.TestCase):
    def test_search_papers_merges_and_dedupes(self):
        arxiv = {"results": [{"title": "Same Paper", "url": "https://arxiv.org/abs/1"}, {"title": "Only arXiv", "url": "https://arxiv.org/abs/2"}]}
        openalex = {"results": [{"title": "Same paper", "url": "https://doi.org/10.1/x"}, {"title": "Only OpenAlex", "url": "https://doi.org/10.1/y"}]}
        with mock.patch.object(h, "search_arxiv", return_value=arxiv), mock.patch.object(h, "search_openalex", return_value=openalex):
            out = h.search_papers("q", max_results=10, settings=dict(h.DEFAULT_SETTINGS))
        titles = [r["title"] for r in out["results"]]
        self.assertEqual(titles, ["Same Paper", "Only arXiv", "Only OpenAlex"])

    def test_search_papers_survives_one_failing_source(self):
        with mock.patch.object(h, "search_arxiv", side_effect=OSError("down")), mock.patch.object(
            h, "search_openalex", return_value={"results": [{"title": "A", "url": "https://doi.org/1"}]}
        ):
            out = h.search_papers("q", settings=dict(h.DEFAULT_SETTINGS))
        self.assertEqual(out["count"], 1)
        self.assertTrue(out["errors"][0].startswith("arxiv:"))


class VerifyUrlsOfflineTest(unittest.TestCase):
    def test_verify_urls_parses_title_description_and_tier(self):
        html_doc = b"<html><head><title>A Study</title><meta name='description' content='About confidence'></head><body><p>Body text here.</p></body></html>"
        sources = {"tier1_domains": ["arxiv.org"]}
        with mock.patch.object(h, "_http_get", return_value=(200, "https://arxiv.org/abs/1", html_doc, "text/html; charset=utf-8")):
            out = h.verify_urls(["https://arxiv.org/abs/1", "https://blog.example.net/x"], sources=sources)
        first, second = out["results"]
        self.assertTrue(first["verified"])
        self.assertTrue(first["is_tier1_domain"])
        self.assertEqual(first["title"], "A Study")
        self.assertEqual(first["description"], "About confidence")
        self.assertIn("Body text", first["excerpt"])
        self.assertFalse(second["is_tier1_domain"])
        self.assertTrue(out["all_verified"])

    def test_verify_urls_reports_http_errors(self):
        import urllib.error

        err = urllib.error.HTTPError("https://x", 404, "Not Found", hdrs=None, fp=None)
        with mock.patch.object(h, "_http_get", side_effect=err):
            out = h.verify_urls(["https://x"], sources={"tier1_domains": []})
        self.assertFalse(out["results"][0]["verified"])
        self.assertEqual(out["results"][0]["status"], 404)
        self.assertFalse(out["all_verified"])


class VoiceAuditTest(unittest.TestCase):
    def setUp(self):
        self.settings = dict(h.DEFAULT_SETTINGS)

    def test_good_draft_passes(self):
        out = h.voice_audit(
            GOOD_DRAFT,
            self.settings,
            verified_evidence_corpus="402 participants 23 studies g = 0.33 g = 0.01",
        )
        self.assertTrue(out["passed"], out)
        self.assertEqual(out["status"], "PASS")
        self.assertEqual(out["hashtags"], ["#AIEngineering", "#SoftwareEngineering"])
        self.assertEqual(out["exclamation_count"], 0)
        self.assertGreaterEqual(out["distinct_source_count"], 2)
        self.assertTrue(out["has_plain_english_study_setup"])

    def test_loud_draft_fails_for_the_right_reasons(self):
        out = h.voice_audit(LOUD_DRAFT, self.settings)
        self.assertFalse(out["passed"])
        joined = " ".join(out["issues"])
        self.assertIn("Loud influencer phrase", joined)
        self.assertIn("exclamation", joined)
        self.assertIn("emoji", joined)
        self.assertIn("too short", joined)
        self.assertTrue(any("Title Case" in w for w in out["warnings"]))

    def test_forbidden_terms_from_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            extra = pathlib.Path(tmp) / "terms.txt"
            extra.write_text("# private\nProject Falcon\n\\bAcme Retail\\b\n", encoding="utf-8")
            text = GOOD_DRAFT.replace("unfamiliar tasks", "Project Falcon work for Acme Retail")
            out = h.voice_audit(text, self.settings, extra_terms_file=str(extra))
        self.assertFalse(out["passed"])
        self.assertIn("Project Falcon", out["issues"][0])
        self.assertIn("Acme Retail", out["issues"][0])

    def test_generic_forbidden_patterns_catch_internal_links(self):
        out = h.voice_audit(GOOD_DRAFT.replace("blank page", "go/secret-doc"), self.settings)
        self.assertFalse(out["passed"])

    def test_fancy_unicode_fonts_fail(self):
        out = h.voice_audit(GOOD_DRAFT.replace("sounding board", "\U0001D400\U0001D408 board"), self.settings)
        self.assertFalse(out["passed"])
        self.assertTrue(any("screen readers" in i for i in out["issues"]))

    def test_em_dash_is_rejected(self):
        out = h.voice_audit(GOOD_DRAFT.replace("final step,", "final step \u2014"), self.settings)
        self.assertFalse(out["passed"])
        self.assertEqual(out["em_dash_count"], 1)
        self.assertTrue(any("em dash" in i.lower() for i in out["issues"]))

    def test_plain_voice_punctuation_and_word_swaps_are_enforced(self):
        out_semi = h.voice_audit(GOOD_DRAFT.replace("final step,", "final step;"), self.settings)
        self.assertFalse(out_semi["passed"])
        self.assertEqual(out_semi["semicolon_count"], 1)
        self.assertTrue(any("semicolon" in i.lower() for i in out_semi["issues"]))

        out_en = h.voice_audit(GOOD_DRAFT.replace("final step,", "final step \u2013"), self.settings)
        self.assertFalse(out_en["passed"])
        self.assertEqual(out_en["en_dash_count"], 1)
        self.assertTrue(any("en dash" in i.lower() for i in out_en["issues"]))

        out_spaced = h.voice_audit(GOOD_DRAFT.replace("final step,", "final step -"), self.settings)
        self.assertFalse(out_spaced["passed"])
        self.assertEqual(out_spaced["spaced_hyphen_count"], 1)
        self.assertTrue(any("spaced hyphen" in i.lower() for i in out_spaced["issues"]))

        out_stiff = h.voice_audit(
            GOOD_DRAFT.replace("Empirical studies show", "A comprehensive study seamlessly leverages"),
            self.settings,
        )
        self.assertFalse(out_stiff["passed"])
        joined_stiff = " ".join(out_stiff["issues"])
        self.assertIn("thorough", joined_stiff)
        self.assertIn("utilises", joined_stiff)

        out_overpromise = h.voice_audit(
            GOOD_DRAFT.replace("boosted creative self-efficacy", "eliminates hallucinations"),
            self.settings,
        )
        self.assertFalse(out_overpromise["passed"])
        self.assertTrue(any("reducing hallucination" in i for i in out_overpromise["issues"]))

    def test_single_source_fragility_fails_when_triangulation_required(self):
        single_source_draft = GOOD_DRAFT.replace("and a 23-study meta-analysis (arXiv:2605.04779)", "")
        out = h.voice_audit(single_source_draft, self.settings, require_triangulation=True)
        self.assertFalse(out["passed"])
        self.assertTrue(any("Single-source fragility" in i for i in out["issues"]))

    def test_unverified_metric_fails_against_corpus(self):
        out = h.voice_audit(
            GOOD_DRAFT,
            self.settings,
            verified_evidence_corpus="402 participants 23 studies g = 0.01",  # missing g = 0.33
        )
        self.assertFalse(out["passed"])
        self.assertIn("g = 0.33", out["unverified_metrics"])

    def test_sources_block_is_excluded_from_prose_word_count_and_links_are_built(self):
        sources_text = (
            "• AI Self-Efficacy Study (arXiv:2412.03963): https://arxiv.org/abs/2412.03963\n"
            "• 23-Study Meta-Analysis (arXiv:2605.04779): https://arxiv.org/abs/2605.04779"
        )
        draft_with_sources = h._ensure_sources_block_in_draft(GOOD_DRAFT, sources_text)
        self.assertIn("Sources:\n•", draft_with_sources)
        self.assertTrue(draft_with_sources.strip().endswith("#AIEngineering #SoftwareEngineering"))
        audit_plain = h.voice_audit(
            GOOD_DRAFT,
            self.settings,
            verified_evidence_corpus="402 participants 23 studies g = 0.33 g = 0.01",
        )
        audit_with_sources = h.voice_audit(
            draft_with_sources,
            self.settings,
            verified_evidence_corpus="402 participants 23 studies g = 0.33 g = 0.01",
        )
        self.assertEqual(audit_plain["word_count"], audit_with_sources["word_count"])
        self.assertGreaterEqual(audit_with_sources["clickable_url_count"], 2)

        cmap = h._build_citation_url_map(sources_text, "", (draft_with_sources,))
        runs = h._build_text_format_runs(draft_with_sources, cmap)
        linked_uris = [
            r["format"]["link"]["uri"]
            for r in runs
            if "link" in r.get("format", {})
        ]
        self.assertIn("https://arxiv.org/abs/2412.03963", linked_uris)
        self.assertIn("https://arxiv.org/abs/2605.04779", linked_uris)


class LocalBackendWriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lra-test-")
        self.settings = dict(h.DEFAULT_SETTINGS, backend="local", local_output_dir=self.tmp, spreadsheet_id="")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _payload(self, **overrides):
        payload = {
            "topic": "AI assistants and the confidence to start",
            "context": "I say yes to more things when an assistant can help me start.",
            "findings": "1. Controlled experiment of 402 participants (arXiv:2412.03963).\n\n2. 23-study meta-analysis (arXiv:2605.04779) found g = 0.33 and g = 0.01.",
            "sources": "- [Paper 1 (arXiv, 2025 - HTTP 200 verified)](https://arxiv.org/abs/2412.03963)\n- [Paper 2 (arXiv, 2026 - HTTP 200 verified)](https://arxiv.org/abs/2605.04779)",
            "option_a": GOOD_DRAFT,
            "option_b": GOOD_DRAFT.replace("I noticed I say yes", "Teams report saying yes"),
            "visual": "- Photo of a notebook sketch",
        }
        payload.update(overrides)
        return payload

    def test_init_then_write_assigns_sequential_topic_ids(self):
        init = h.init_sheet(self.settings)
        self.assertEqual(init["backend"], "local")
        first = h.write_to_sheet(self._payload(), settings=self.settings)
        self.assertTrue(first["written"], first)
        self.assertEqual(first["topic_id"], "#R01")
        self.assertEqual(first["sheet_row_1_based"], 3)
        second = h.write_to_sheet(self._payload(topic="Second topic"), settings=self.settings)
        self.assertEqual(second["topic_id"], "#R02")
        self.assertEqual(second["sheet_row_1_based"], 4)
        backlog = h.read_backlog(self.settings)
        self.assertEqual(backlog["count"], 2)
        self.assertEqual(backlog["topics"][0]["status"], h.STATUS_DRAFTED)
        draft_file = pathlib.Path(first["write_result"]["draft_file"])
        self.assertTrue(draft_file.exists())
        self.assertIn("## Option A Draft (Personal Bridge)", draft_file.read_text(encoding="utf-8"))

    def test_queued_topic_row_is_reused(self):
        h.init_sheet(self.settings)
        backend = h.LocalBackend(self.settings)
        backend.write_backlog_row(2, ["#R07", "AI assistants and confidence", "ctx", "Queued", "", "", "", "", "", "", ""])
        out = h.write_to_sheet(self._payload(), settings=self.settings)
        self.assertEqual(out["topic_id"], "#R07")
        self.assertEqual(out["sheet_row_1_based"], 3)
        rows = backend.backlog_rows()
        self.assertEqual(rows[2][3], h.STATUS_DRAFTED)

    def test_failed_audit_refuses_to_write(self):
        h.init_sheet(self.settings)
        out = h.write_to_sheet(self._payload(option_a=LOUD_DRAFT), settings=self.settings)
        self.assertFalse(out["written"])
        self.assertFalse(out["audit_option_a"]["passed"])
        self.assertEqual(h.read_backlog(self.settings)["count"], 0)

    def test_add_to_schedule_appends_post_row(self):
        h.init_sheet(self.settings)
        out = h.write_to_sheet(self._payload(add_to_schedule=True, schedule_option="B"), settings=self.settings)
        self.assertEqual(out["scheduled"]["post_id"], "Post #01")
        rows = h.LocalBackend(self.settings).schedule_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "Post #01")
        self.assertTrue(rows[1][8].startswith("Teams report saying yes"))

    def test_dry_run_writes_nothing(self):
        h.init_sheet(self.settings)
        out = h.write_to_sheet(self._payload(), dry_run=True, settings=self.settings)
        self.assertTrue(out["dry_run"])
        self.assertEqual(h.read_backlog(self.settings)["count"], 0)

    def test_cli_exit_code_2_when_audit_fails(self):
        h.init_sheet(self.settings)
        payload_path = pathlib.Path(self.tmp) / "payload.json"
        payload_path.write_text(json.dumps(self._payload(option_b=LOUD_DRAFT)), encoding="utf-8")
        config_path = pathlib.Path(self.tmp) / "cfg.json"
        config_path.write_text(json.dumps({"backend": "local", "local_output_dir": self.tmp}), encoding="utf-8")
        with mock.patch("sys.stdout"):
            code = h.main(["--config", str(config_path), "write-to-sheet", "--json-file", str(payload_path)])
        self.assertEqual(code, 2)


class SettingsTest(unittest.TestCase):
    def test_env_overrides_and_placeholder_sheet_id(self):
        with mock.patch.dict(os.environ, {"HQ_BACKEND": "local", "LRA_MAX_WORDS": "200", "LRA_SPREADSHEET_ID": "PASTE_YOUR_ID"}):
            settings = h.load_settings()
        self.assertEqual(settings["backend"], "local")
        self.assertEqual(settings["max_words"], 200)
        self.assertEqual(settings["spreadsheet_id"], "")

    def test_choose_backend_falls_back_to_local_without_credentials(self):
        settings = dict(h.DEFAULT_SETTINGS, backend="auto", spreadsheet_id="", local_output_dir=tempfile.gettempdir())
        backend, reason = h.choose_backend(settings)
        self.assertEqual(backend.name, "local")
        self.assertIn("no spreadsheet_id", reason)

    def test_doctor_runs_offline_and_reports_pdf_extractor(self):
        settings = dict(h.load_settings(), backend="local")
        out = h.doctor(settings)
        self.assertEqual(out["backend_selected"], "local")
        self.assertEqual(out["version"], h.VERSION)
        self.assertIn("pdf_extractor", out)
        self.assertIn(out["pdf_extractor"]["backend"], ("pdftotext", "pypdf", "html-only"))
        self.assertGreater(out["rss_feeds"], 10)
        self.assertGreater(out["forbidden_term_patterns"], 5)


if __name__ == "__main__":
    unittest.main()
