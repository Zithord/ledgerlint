"""Deterministic fixture provider for synthetic semantic checks."""

import json
from collections.abc import Iterable

from ledgerlint.llm.semantic import _DATA_END, _DATA_START

_SYNTHETIC_MEMOS = frozenset(
    {
        "Synthetic sale",
        "Synthetic purchase",
        "Synthetic expense",
        "Synthetic payment",
        "Synthetic monthly rent",
    }
)


class MockProvider:
    """Recognize synthetic miscodings and optionally simulate noisy responses."""

    def __init__(
        self,
        *,
        false_positive_counterparties: Iterable[str] = (),
        malformed_counterparties: Iterable[str] = (),
    ) -> None:
        """Configure deterministic warning and malformed-response triggers."""
        self._false_positives = frozenset(false_positive_counterparties)
        self._malformed = frozenset(malformed_counterparties)

    def complete(self, prompt: str, *, temperature: float) -> str:
        """Complete a semantic prompt without sampling or external calls."""
        lines = json.loads(prompt.partition(_DATA_START)[2].partition(_DATA_END)[0])
        if any(
            line["memo"] in _SYNTHETIC_MEMOS
            and line["account_code"] in {"6051", "6601"}
            and (line["memo"], line["account_code"], line["direction"])
            != ("Synthetic sale", "6051", "C")
            for line in lines
        ):
            return '{"suspect":true,"confidence":0.95,"reason":"Synthetic miscoding."}'
        counterparties = {line["counterparty"] for line in lines}
        if self._malformed & counterparties:
            return "not JSON"
        if self._false_positives & counterparties:
            return '{"suspect":true,"confidence":0.6,"reason":"Simulated false alarm."}'
        return '{"suspect":false,"confidence":0.9,"reason":"No synthetic mismatch."}'
