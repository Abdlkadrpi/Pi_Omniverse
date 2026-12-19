import logging
from pathlib import Path
import unittest
from flask import Flask, request

import deploy_omniverse_sovereignty as sovereignty_mod


def _build_test_app_with_guard() -> tuple[Flask, list[str]]:
    app = Flask(__name__)
    warnings: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.levelno >= logging.WARNING:
                warnings.append(record.getMessage())

    guard_logger = logging.getLogger("Omniverse-Tripoli-Security-Test")
    guard_logger.setLevel(logging.WARNING)
    guard_logger.propagate = False
    guard_logger.handlers.clear()
    guard_logger.addHandler(_ListHandler())

    allowed_agents = (
        "PiBrowser",
        "Render",
        "OmniverseNode",
        "Python-requests",
        "Mozilla/",
        "curl/",
    )
    auth_or_gate_headers = (
        "Authorization",
        "Cookie",
        "X-Omniverse-Founder-Sig",
        "X-Omniverse-PQC-Scheme",
        "X-Omniverse-PQC-Proof",
    )

    @app.before_request
    def _policy_warning_gate():
        xff = request.headers.get("X-Forwarded-For", "")
        client_ip = xff.split(",")[0].strip() if xff else (request.remote_addr or "")
        user_agent = request.headers.get("User-Agent", "")
        is_loopback_healthcheck = (
            (request.remote_addr or "").strip() in {"127.0.0.1", "::1"}
            and not (xff or "").strip()
            and request.method in {"GET", "HEAD"}
            and request.path == "/"
            and user_agent.startswith("Go-http-client/")
            and not any(request.headers.get(h) for h in auth_or_gate_headers)
        )
        if not any(agent in user_agent for agent in allowed_agents) and not is_loopback_healthcheck:
            if not request.path.startswith(("/static", "/health", "/api/node/status", "/api/v1/swarm/status")):
                guard_logger.warning(
                    f"مخالفة سياسية مرصودة [GDPR/Pi Policy]: عنوان IP غير مصرح به -> {client_ip} | UA: {user_agent}"
                )

    @app.route("/", methods=["GET", "HEAD", "POST"])
    def index():
        return "ok", 200

    @app.route("/api/v1/lyo/eval-settlement", methods=["POST"])
    def settlement():
        return {"error": "founder_auth_required", "settled": False}, 401

    return app, warnings


class TestRenderHealthcheckGuard(unittest.TestCase):
    def test_source_guard_contains_strict_loopback_conditions(self):
        src = Path(sovereignty_mod.__file__).read_text(encoding="utf-8")
        for required in (
            "is_loopback_healthcheck",
            "auth_or_gate_headers",
            "X-Omniverse-Founder-Sig",
            "X-Omniverse-PQC-Proof",
            'request.path == "/"',
            'request.method in {"GET", "HEAD"}',
            "not (xff or \"\").strip()",
        ):
            self.assertIn(required, src)

    def test_clean_loopback_healthcheck_does_not_emit_warning(self):
        app, warnings = _build_test_app_with_guard()
        client = app.test_client()

        resp = client.head("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}, headers={"User-Agent": "Go-http-client/1.1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(warnings, [])

    def test_loopback_with_auth_header_still_emits_warning(self):
        app, warnings = _build_test_app_with_guard()
        client = app.test_client()

        resp = client.get(
            "/",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"User-Agent": "Go-http-client/1.1", "Authorization": "Bearer fake-token"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(warnings), 1)
        self.assertIn("GDPR/Pi Policy", warnings[0])

    def test_loopback_with_founder_sig_still_emits_warning(self):
        app, warnings = _build_test_app_with_guard()
        client = app.test_client()

        resp = client.get(
            "/",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"User-Agent": "Go-http-client/1.1", "X-Omniverse-Founder-Sig": "deadbeef"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(warnings), 1)

    def test_spoofed_xff_is_not_exempted(self):
        app, warnings = _build_test_app_with_guard()
        client = app.test_client()

        resp = client.get(
            "/",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"User-Agent": "Go-http-client/1.1", "X-Forwarded-For": "203.0.113.50"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(warnings), 1)
        self.assertIn("203.0.113.50", warnings[0])

    def test_sensitive_route_is_not_exempted_and_stays_protected(self):
        app, warnings = _build_test_app_with_guard()
        client = app.test_client()

        resp = client.post(
            "/api/v1/lyo/eval-settlement",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
            headers={"User-Agent": "Go-http-client/1.1", "X-Omniverse-PQC-Proof": "bad"},
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(len(warnings), 1)


if __name__ == "__main__":
    unittest.main()
