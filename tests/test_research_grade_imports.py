"""Research-grade code must not use the legacy equity-app indicator and pattern implementations (owner approved 2026-11-18,
INTEGRITY_REMEDIATION_PLAN.md P2-A). The capability audit showed them non-causal (find_peaks pivots), defective (H&S neckline
from highs) or inconsistent with the documented definitions (Cutler RSI; simple-mean ATR). Production code is unchanged."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESEARCH_GRADE = [
    *ROOT.glob("src/backtest/research_*.py"), *ROOT.glob("src/backtest/gold/*.py"), *ROOT.glob("src/backtest/exploratory_futures/*.py"),
    *ROOT.glob("src/research/advanced_price_action/*.py"), *ROOT.glob("src/research/causal_patterns*.py"),
    ROOT / "src/research/tradingview_reproducible_indicators.py", *ROOT.glob("src/paper_execution/*.py"),
    *ROOT.glob("scripts/research/*.py"), *ROOT.glob("scripts/gold/*.py"), *ROOT.glob("scripts/tradingview/*.py"),
]
DENIED_MODULES = {"src.processors.patterns", "src.processors.indicators", "src.research.pattern_detection_rules", "src.research.chart_patterns"}
DENIED_SYMBOLS = {"src.research.chart_indicators": {"_rsi", "_atr", "_ema", "detect_support_resistance_zones"},
                  "src.research.ticker_orchestrator": {"_rsi", "_atr"}, "src.research.arca_options_scan": {"_rsi"},
                  "src.research.weekly_expectancy": {"_atr_from_df"}}


def violations(path: Path) -> list[str]:
    """Denied modules imported at all; denied symbols imported by name or used through a module alias (alias._rsi)."""
    out, aliases = [], {}
    tree = ast.parse(path.read_text(errors="ignore"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in DENIED_MODULES:
                    out.append(a.name)
                elif a.name in DENIED_SYMBOLS:
                    aliases[a.asname or a.name] = a.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module in DENIED_MODULES:
                out.append(node.module)
            for a in node.names:
                full = f"{node.module}.{a.name}"
                if full in DENIED_MODULES:
                    out.append(full)
                elif a.name in DENIED_SYMBOLS.get(node.module, set()):
                    out.append(full)
                elif full in DENIED_SYMBOLS:                      # `from src.research import chart_indicators as C`
                    aliases[a.asname or a.name] = full
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            module = aliases[node.value.id]
            if node.attr in DENIED_SYMBOLS[module]:
                out.append(f"{module}.{node.attr}")
    return out


def test_research_grade_code_does_not_import_legacy_implementations():
    hits = {str(p.relative_to(ROOT)): v for p in RESEARCH_GRADE if p.exists() and (v := violations(p))}
    assert not hits, f"research-grade code imports legacy implementations (use the verified ones): {hits}"


def test_the_guard_catches_a_legacy_import(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text("from src.research.pattern_detection_rules import run_all_pattern_rules\n"
                     "from src.research.chart_indicators import _rsi\nimport src.processors.patterns\n"
                     "from src.research import ticker_orchestrator as T\nx = T._atr\n"
                     "from src.research import arca_options_scan as S\ny = S.underlying_context\n")
    assert sorted(violations(probe)) == ["src.processors.patterns", "src.research.chart_indicators._rsi",
                                         "src.research.pattern_detection_rules", "src.research.ticker_orchestrator._atr"]
