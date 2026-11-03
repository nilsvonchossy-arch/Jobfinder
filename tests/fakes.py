"""Fake Anthropic-Client für Tests (kein Netzwerk, kein API-Key)."""
from types import SimpleNamespace


def make_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                              cache_read_input_tokens=900, cache_creation_input_tokens=0),
    )


class FakeClient:
    """Gibt nacheinander die vorgegebenen Antworten zurück und merkt sich die Requests."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.requests = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        item = self._texts.pop(0)
        if callable(item):
            return item(kwargs)
        if isinstance(item, Exception):
            raise item
        return make_response(item)
