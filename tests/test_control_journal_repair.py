"""Journal-only control repair for MNQ-C1 forward v3: what it forwards, and that it never changes a trade."""
from src.paper_execution.control_journal_repair import OneFilteredRecordPerBar


class Inner:
    def __init__(self, emits, signal):
        self.emits, self.signal, self.seed = emits, signal, 7

    def on_minute(self, m, emit):
        for kind, p in self.emits:
            emit(kind, **p)
        return self.signal


def run(emits, signal="SIG"):
    seen = []
    out = OneFilteredRecordPerBar(Inner(emits, signal)).on_minute(None, lambda k, **p: seen.append((k, p)))
    return out, seen


def f(bar, cand, blockers=("x",)):
    return ("RULE_EVAL", {"result": "FILTERED", "candidate": cand, "blockers": list(blockers), "bar_end": bar})


def test_single_and_identical_records_pass_unchanged_and_the_signal_is_untouched():
    out, seen = run([f("10:05", "long"), f("10:05", "long"), ("OTHER", {"a": 1})])
    assert out == "SIG" and seen == [("OTHER", {"a": 1}), f("10:05", "long")]


def test_distinct_records_on_one_bar_become_one_combined_record():
    out, seen = run([f("10:05", "long", ["a"]), f("10:05", "short", ["b"]), f("10:05", "long", ["a"]), f("10:10", "short")])
    assert out == "SIG"
    assert seen[0] == ("RULE_EVAL", {"result": "FILTERED", "candidate": ["long", "short"], "blockers": ["a", "b"], "bar_end": "10:05"})
    assert seen[1] == f("10:10", "short") and len(seen) == 2


def test_attributes_are_delegated():
    assert OneFilteredRecordPerBar(Inner([], None)).seed == 7
