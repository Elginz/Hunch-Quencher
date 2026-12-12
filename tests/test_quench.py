import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import quench  # noqa: E402
import research_engine as engine  # noqa: E402


class FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class DotenvAndConfigTest(unittest.TestCase):
    def test_load_dotenv_reads_values_without_overriding_existing_env(self):
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text(
                '# comment\n'
                'GEMINI_API_KEY="gem-key-from-file"\n'
                "export OPENAI_API_KEY='oa-key-from-file'\n"
                "EMPTY_KEY=\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "already-set"}, clear=True):
                loaded = quench.load_dotenv(env_file)
                self.assertEqual(loaded["GEMINI_API_KEY"], "gem-key-from-file")
                self.assertEqual(os.environ["GEMINI_API_KEY"], "already-set")
                self.assertEqual(os.environ["OPENAI_API_KEY"], "oa-key-from-file")
                self.assertNotIn("EMPTY_KEY", os.environ)

    def test_resolve_llm_config_detects_each_provider(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gk-123"}, clear=True):
            cfg = quench.resolve_llm_config()
            self.assertEqual(cfg["provider"], "gemini")
            self.assertEqual(cfg["api_key"], "gk-123")
            self.assertEqual(cfg["model"], "gemini-2.5-flash")

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-456"}, clear=True):
            cfg = quench.resolve_llm_config()
            self.assertEqual(cfg["provider"], "openai")
            self.assertEqual(cfg["api_key"], "sk-456")
            self.assertEqual(cfg["model"], "gpt-4o-mini")

        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ak-789"}, clear=True):
            cfg = quench.resolve_llm_config()
            self.assertEqual(cfg["provider"], "anthropic")
            self.assertEqual(cfg["api_key"], "ak-789")
            self.assertEqual(cfg["model"], "claude-3-5-sonnet-latest")

        with mock.patch.dict(
            os.environ,
            {"OPENAI_BASE_URL": "http://localhost:11434/v1", "HQ_MODEL": "llama3.1"},
            clear=True,
        ):
            cfg = quench.resolve_llm_config()
            self.assertEqual(cfg["provider"], "openai-compatible")
            self.assertEqual(cfg["base_url"], "http://localhost:11434/v1")
            self.assertEqual(cfg["api_key"], "local")
            self.assertEqual(cfg["model"], "llama3.1")

    def test_resolve_llm_config_rejects_unknown_provider(self):
        with self.assertRaises(quench.LLMError):
            quench.resolve_llm_config(provider_override="not-a-provider")


class ProviderAdapterOfflineTest(unittest.TestCase):
    def test_call_llm_gemini_formats_headers_and_parses_text(self):
        captured = {}

        def fake_urlopen(req, timeout=90):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse(
                {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
            )

        cfg = {"provider": "gemini", "api_key": "gem-secret", "model": "gemini-2.5-flash", "base_url": ""}
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = quench.call_llm(cfg, "sys prompt", "usr prompt", expect_json=True)
        self.assertEqual(out, '{"ok": true}')
        self.assertIn("gemini-2.5-flash:generateContent", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "gem-secret")
        self.assertEqual(captured["body"]["generationConfig"]["responseMimeType"], "application/json")

    def test_call_llm_openai_and_anthropic_format_requests_correctly(self):
        captured = {}

        def fake_oa(req, timeout=90):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return FakeHTTPResponse({"choices": [{"message": {"content": '{"verdict": "Wrong"}'}}]})

        oa_cfg = {"provider": "openai", "api_key": "oa-secret", "model": "gpt-4o-mini", "base_url": ""}
        with mock.patch("urllib.request.urlopen", side_effect=fake_oa):
            out = quench.call_llm(oa_cfg, "sys", "usr")
        self.assertEqual(out, '{"verdict": "Wrong"}')
        self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(captured["headers"]["authorization"], "Bearer oa-secret")

        def fake_ant(req, timeout=90):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return FakeHTTPResponse({"content": [{"type": "text", "text": '{"verdict": "Supported"}'}]})

        ant_cfg = {"provider": "anthropic", "api_key": "ant-secret", "model": "claude-3-5-sonnet-latest", "base_url": ""}
        with mock.patch("urllib.request.urlopen", side_effect=fake_ant):
            out2 = quench.call_llm(ant_cfg, "sys", "usr")
        self.assertEqual(out2, '{"verdict": "Supported"}')
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(captured["headers"]["x-api-key"], "ant-secret")


class WorkflowAndRevisionTest(unittest.TestCase):
    def test_parse_json_object_handles_fenced_json(self):
        raw = 'Here is the result:\n```json\n{"verdict": "Partially Supported", "score": 2}\n```'
        parsed = quench.parse_json_object(raw)
        self.assertEqual(parsed["verdict"], "Partially Supported")
        self.assertEqual(parsed["score"], 2)

    def test_non_tech_curiosity_is_not_blocked_by_software_domain_anchor(self):
        items = [
            {
                "title": "Cold water immersion and muscle recovery after resistance exercise",
                "summary_snippet": "A randomized controlled trial measuring cold water immersion recovery in 32 athletes.",
                "authors_conclusion": "Cold immersion reduced soreness by 18% but blunted hypertrophy gains.",
                "notable_facts_and_metrics": ["18%"],
            }
        ]
        core = engine._extract_core_tokens("Does cold water immersion speed up muscle recovery?")
        annotated = engine._annotate_relevance_and_force_fit(items, core)
        self.assertIsNone(annotated[0]["force_fit_warning"])

    def test_synthesize_auto_revises_failed_draft_and_renders_both_outputs(self):
        bad_post = (
            "Most teams think extra reasoning time always breaks accuracy — and that is unprecedented. "
            "In a controlled experiment of 40 tasks, accuracy improved by 14%.\n\n"
            "Sources:\nhttps://arxiv.org/abs/2603.09906\nhttps://arxiv.org/abs/2605.17672\n"
            "#AIEngineering #Research #MachineLearning"
        )
        good_post = (
            "Most people assume thinking longer makes an AI model hallucinate more. "
            "However, controlled experiments on reasoning traces point to a more specific split.\n\n"
            "In a controlled benchmark across reasoning models (arXiv:2603.09906), extra reasoning tokens "
            "helped models recall facts more reliably overall, lifting accuracy by 14% when early steps stayed grounded. "
            "A second empirical study across 4,000 traces (arXiv:2605.17672) found that 38% of extra tokens were simply "
            "redundant checks after the model had already reached its answer. Hallucination spiked mainly when one wrong "
            "guess appeared early and later steps defended it.\n\n"
            "So extra thinking time does not automatically cause hallucinations, unless a false step slips in early "
            "and gets reinforced. The next time an AI assistant starts going in circles on your prompt, give it the key "
            "facts upfront or start a clean thread.\n\n"
            "Sources:\n"
            "https://arxiv.org/abs/2603.09906\n"
            "https://arxiv.org/abs/2605.17672\n\n"
            "#AIEngineering #MachineLearning #SoftwareEngineering"
        )

        responses = iter(
            [
                json.dumps(
                    {
                        "verdict": "Partially Supported",
                        "title": "Does overthinking cause AI hallucinations?",
                        "short_answer": "Extra reasoning helps recall overall, and mainly backfires when an early guess is wrong.",
                        "what_holds_up": ["Early wrong assumptions can compound across long chains (arXiv:2603.09906)."],
                        "where_it_breaks_down": ["38% of extra tokens are harmless redundant checks (arXiv:2605.17672)."],
                        "overlooked_fact": "Extra tokens lifted factual recall by 14% when initial premises were right.",
                        "sources": [
                            {
                                "title": "Reasoning Buffer Study",
                                "url": "https://arxiv.org/abs/2603.09906",
                                "study_setup": "controlled benchmark across reasoning models",
                                "takeaway": "Extra tokens improved recall by 14% when grounded.",
                            },
                            {
                                "title": "Post-Convergence Trace Audit",
                                "url": "https://arxiv.org/abs/2605.17672",
                                "study_setup": "empirical study of 4,000 traces",
                                "takeaway": "38% of extra tokens were redundant verification.",
                            },
                        ],
                        "social_post": bad_post,
                    }
                ),
                json.dumps({"social_post": good_post}),
            ]
        )

        def fake_llm(sys_p, usr_p, **kwargs):
            return next(responses)

        evidence = {
            "evidence_digest": [
                {
                    "title": "Reasoning Buffer Study",
                    "url": "https://arxiv.org/abs/2603.09906",
                    "study_setup": "controlled benchmark across reasoning models",
                },
                {
                    "title": "Post-Convergence Trace Audit",
                    "url": "https://arxiv.org/abs/2605.17672",
                    "study_setup": "empirical study of 4,000 traces",
                },
            ],
            "article_digest": [],
            "verified_corpus": "Accuracy improved by 14% across reasoning models. In 4,000 traces, 38% of extra tokens were redundant checks.",
            "dropped_paywalled_or_abstract_only": 3,
            "absolutist_warnings": [],
        }

        settings = engine.load_settings()
        synthesis = quench.synthesize_brief_and_post(
            "Does overthinking make reasoning models hallucinate more?",
            evidence,
            settings,
            fake_llm,
            max_revisions=1,
        )
        self.assertEqual(synthesis["revisions_used"], 1)
        self.assertTrue(synthesis["audit"]["passed"], synthesis["audit"].get("issues"))

        md = quench.render_markdown_report(
            "Does overthinking make reasoning models hallucinate more?",
            {
                "supporting_query": "reasoning hallucination",
                "neutral_query": "reasoning tokens factual recall",
                "counter_query": "overthinking redundant verification",
            },
            evidence,
            synthesis,
            "gemini (gemini-2.5-flash)",
        )
        self.assertIn("## Short Answer", md)
        self.assertIn("## One Overlooked Fact", md)
        self.assertIn("## Shareable Social Post Draft (Voice & Evidence Audit: PASSED)", md)
        self.assertIn("https://arxiv.org/abs/2603.09906", md)


if __name__ == "__main__":
    unittest.main()
