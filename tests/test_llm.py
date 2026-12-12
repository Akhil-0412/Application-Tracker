"""chat_json provider fallback (no network)."""

from src.applier import llm


def test_chat_json_falls_through_invalid_json(monkeypatch):
    seen = []

    def fake_chat(messages, tier="fast", json_mode=False, exclude=()):
        seen.append(exclude)
        return ('{"a": 1' if not exclude else '{"a": 2}'), ("p1" if not exclude else "p2")
    monkeypatch.setattr(llm, "chat", fake_chat)
    assert llm.chat_json([]) == ({"a": 2}, "p2") and seen == [(), ("p1",)]


def test_turso_rows_support_index_access():
    from src.turso_client import TursoCursor
    cur = TursoCursor({"cols": [{"name": "id"}, {"name": "n"}], "rows": [[{"type": "text", "value": "a"}, {"type": "integer", "value": "2"}]]})
    r = cur.fetchone()
    assert r[0] == "a" and r["n"] == 2 and dict(r) == {"id": "a", "n": 2}
