"""Issue #3265：URL userinfo 口令含未编码 @ / / 时仍需完整脱敏。"""

import json

from boss_agent_cli.output import envelope_error, redact_sensitive_text


def test_password_with_at_sign_is_fully_redacted() -> None:
    assert (
        redact_sensitive_text("https://alice:p@ss@proxy.example/v1")
        == "https://alice:[REDACTED]@proxy.example/v1"
    )


def test_password_with_slash_is_fully_redacted() -> None:
    assert (
        redact_sensitive_text("https://alice:p/ss@proxy.example/v1")
        == "https://alice:[REDACTED]@proxy.example/v1"
    )


def test_password_with_slash_preserves_path_at_sign() -> None:
    assert (
        redact_sensitive_text("https://alice:p/ss@proxy.example/v1/a@b")
        == "https://alice:[REDACTED]@proxy.example/v1/a@b"
    )


def test_existing_userinfo_shapes_are_preserved() -> None:
    assert (
        redact_sensitive_text("https://alice:s3cretPass@proxy.example/v1")
        == "https://alice:[REDACTED]@proxy.example/v1"
    )
    assert (
        redact_sensitive_text("连接 http://:pw@127.0.0.1:8080 失败")
        == "连接 http://:[REDACTED]@127.0.0.1:8080 失败"
    )
    assert (
        redact_sensitive_text("socks5://u:p@h:1080，然后重试")
        == "socks5://u:[REDACTED]@h:1080，然后重试"
    )
    assert (
        redact_sensitive_text("访问 https://user:pass@host/p")
        == "访问 https://user:[REDACTED]@host/p"
    )


def test_url_without_userinfo_is_not_rewritten() -> None:
    text = "http://host:8080/a@b，然后重试"
    assert redact_sensitive_text(text) == text


def test_error_envelope_never_leaks_password_tail() -> None:
    envelope = envelope_error(
        "probe",
        code="INVALID_PARAM",
        message="代理 https://alice:p@ss@proxy.example 不可用",
    )
    payload = json.loads(envelope)

    assert payload["error"]["message"] == "代理 https://alice:[REDACTED]@proxy.example 不可用"
