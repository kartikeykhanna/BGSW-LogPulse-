import json
import unittest
from unittest.mock import patch

from logpulse.explain import explain_findings, explanation_html, LocalModelError


class ExplanationTests(unittest.TestCase):
    def finding(self):
        return {
            "type": "error burst", "severity": "high", "start": 300,
            "signals": ["Error count above its expected range"],
            "metrics": {"errors": {"observed": 55, "expected": 0, "lower": 0, "upper": 5.25}},
            "scope": "service:PRIVATE_SERVICE",
            "snippets": [{"source": "/PRIVATE_PATH", "text": "PRIVATE_LOG_LINE"}],
            "patterns": [{"pattern": "PRIVATE_PATTERN"}],
        }

    def replies(self, text, refs, **info):
        return [
            {"models": [{"name": "example:latest"}]},
            {"details": {"format": "gguf"}, **info},
            {"message": {"content": json.dumps({"explanations": [
                {"finding": "0", "explanation": text, "evidence": refs}
            ]})}},
        ]

    def test_request_uses_measurements_without_sending_raw_log_text(self):
        row = self.finding()
        with patch("logpulse.explain._request", side_effect=self.replies(
            "The detector saw 55 errors where it expected 0.", ["F1", "F2"]
        )) as request:
            result = explain_findings([row], "example")
        self.assertEqual(result["status"], "Explained 1 of 1 selected findings.")
        self.assertEqual(row["severity"], "high")
        self.assertIn("55", result["findings"]["0"]["evidence"]["F2"])
        payload = str(request.call_args.args[2])
        self.assertNotIn("PRIVATE_", payload)
        self.assertNotIn("tools", request.call_args.args[2])

    def test_rejects_invented_numbers_and_unknown_evidence(self):
        for text, refs in [
            ("The detector saw 999 errors in this window.", ["F2"]),
            ("The detector saw 55 errors in this window.", ["F99"]),
        ]:
            with self.subTest(text=text, refs=refs), patch("logpulse.explain._request", side_effect=self.replies(text, refs)):
                self.assertEqual(explain_findings([self.finding()], "example")["findings"], {})

    def test_adds_detector_evidence_when_the_model_omits_a_citation(self):
        with patch("logpulse.explain._request", side_effect=self.replies(
            "The detector saw 55 errors in this window.", ["F1"]
        )):
            result = explain_findings([self.finding()], "example")
        self.assertIn("Observed error lines: 55", result["findings"]["0"]["evidence"]["F2"])

    def test_cloud_and_unavailable_models_keep_deterministic_output(self):
        with patch("logpulse.explain._request", side_effect=self.replies(
            "This model response should never be requested.", ["F2"], remote_host="https://example.invalid"
        )) as request:
            result = explain_findings([self.finding()], "example")
            self.assertEqual(request.call_count, 2)
            self.assertIn("remote", result["status"])
        with patch("logpulse.explain._request", side_effect=LocalModelError("Local runtime unavailable.")) as request:
            result = explain_findings([self.finding()], "example")
            self.assertEqual(request.call_count, 1)
            self.assertEqual(result["findings"], {})
            self.assertIn("unavailable", result["status"])

    def test_model_text_is_escaped_in_the_report(self):
        rendered = explanation_html({"text": "<script>alert()</script>", "evidence": {"F1": "<expected>"}})
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("&lt;expected&gt;", rendered)


if __name__ == "__main__":
    unittest.main()
