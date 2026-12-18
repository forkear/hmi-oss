from hmi.monitor import describe, redact


def test_redact_secrets():
    out = redact("API_KEY=abcdef123456 y Bearer abcdefghijklmnop y sk-abcdefghijklmnopqrst")
    assert "abcdef123456" not in out and "abcdefghijklmnop" not in out and "sk-abc" not in out


def test_describe_terminal():
    d = describe("terminal", {"command": "ls"}, '{"output": "a\\nb", "exit_code": 0}', None)
    assert d["kind"] == "terminal" and d["output"] == "a\nb" and d["exit_code"] == 0
