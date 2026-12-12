"""MNQ-QQQFLOW-SUPPORT-v1 Amendment 3: TradingView's current List-of-trades column "Adverse excursion USD"
is read as the trade's drawdown, exactly like the older "Drawdown USD" (synthetic rows only)."""
from src.research import mnq_qqqflow_analysis as A


def _rows(dd_column):
    # A winning short: filled at 100, exited at 96 (target), but it went 2.5 points against the position first ($50).
    entry = {"Trade number": "1", "Type": "Entry short", "Date and time": "2016-03-01 10:00", "Price USD": "100",
             "Signal": "E1|L=100|a=4|st=102|tg=96|drb=-0.8|lv=SSL", dd_column: "0"}
    exit_ = {"Trade number": "1", "Type": "Exit short", "Date and time": "2016-03-01 11:00", "Price USD": "96",
             "Signal": "TGT", dd_column: "-50"}
    return [entry, exit_]


def test_adverse_excursion_column_equals_legacy_drawdown_column():
    new, = A.units_from_e1(_rows("Adverse excursion USD"))
    old, = A.units_from_e1(_rows("Drawdown USD"))
    assert new.adverse_ticks == old.adverse_ticks == 10      # $50 / $5 per NQ tick
    assert new.gross_ticks == old.gross_ticks == 16


def test_unknown_column_still_falls_back_to_the_realised_adverse_move():
    unit, = A.units_from_e1(_rows("Some other column"))
    assert unit.adverse_ticks == 0                            # a winner's realised adverse move is zero
