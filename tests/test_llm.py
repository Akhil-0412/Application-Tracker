"""chat_json provider fallback (no network)."""

from src.applier import llm


def test_chat_json_falls_through_invalid_json(monkeypatch):
    seen = []

    def fake_chat(messages, tier="fast", json_mode=False, exclude=()):
        seen.append(exclude)
        return ('{"a": 1' if not exclude else '{"a": 2}'), ("p1" if not exclude else "p2")
    monkeypatch.setattr(llm, "chat", fake_chat)
    assert llm.chat_json([]) == ({"a": 2}, "p2") and seen == [(), ("p1",)]
