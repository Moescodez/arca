"""Registered native TradingView presets (multi-market). The workflow runs nothing that is not listed here.

Each preset pins: the Pine source and its sha256, the chart (symbol, interval, session), the Strategy Tester date
window, the properties TradingView must show, the coverage receipt it must print, the export's point value, and how
results are judged. Adding a market means adding a preset here (new versioned id), never editing a registered one.

Date windows are checked before anything opens: protected windows refuse everywhere (protected.assert_permitted), and
a gold window must lie entirely in the warm-up and development partitions (specs.partition_of), so a range that
touches validation (2026-01-02 onward) is refused.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Preset:
    id: str
    kind: str                      # 'demo' | 'engineering_verification' | 'research_trial'
    instrument: str                # for protected-window checks
    source: Path
    source_sha256: str
    title: str                     # strategy() title: the save-dialog default and the report label
    symbol: str                    # typed into TradingView's symbol search
    chart_ids: tuple               # accepted "Chart for <id>" descriptions
    symbol_short: str
    interval_label: str            # row label in the Chart interval menu
    interval_minutes: int
    session: str                   # 'RTH' | 'ETH' | 'ANY' (no session toggle, e.g. spot FX)
    date_from: str
    date_to: str
    property_values: tuple         # values that must appear in Strategy properties
    forbidden_property_values: tuple = ()
    input_combos: tuple = ()       # AXComboBox values that must be present in Inputs
    coverage_pattern: str = ''
    point_value: float = 1.0
    parity: str | None = None      # analysis module for this preset
    search_result: str | None = None   # exact result-row text to click in symbol search (else Enter)
    display_name: str = ''         # owner-facing name for the run's layout and script (owner, 2026-11-16)
    notes: str = ''
    partitions: tuple = field(default=())   # allowed gold partitions, if any
    toggles: bool = True           # False: inputs come from the Pine defaults; no Coverage/Execute checkboxes exist
    report_timeout: int = 40       # seconds to wait for the Deep Backtesting report
    export_first_by: str = ''      # export must contain a trade on or before this date, else Deep Backtesting is unfinished
    script_type: str = 'Strategy'  # Pine editor 'Create new' item: 'Strategy' or 'Indicator' (workflow v36 table presets)
    table_shots: tuple = ()        # workflow v36: ((name, estimator mode, results page), ...) captured as window screenshots
    capture_settle: int = 30       # seconds to wait after adding the script or changing the mode, before a capture

    @property
    def date_button(self) -> str:
        f = lambda s: date.fromisoformat(s).strftime('%b %-d, %Y')
        return f'{f(self.date_from)} — {f(self.date_to)}'

    @property
    def export_prefix(self) -> str:
        return self.title.replace(' ', '_') + '_'


PRESETS = {
    'TV-MNQ-OR_RETEST-15-2R-demo-v1': Preset(
        id='TV-MNQ-OR_RETEST-15-2R-demo-v1', kind='demo', instrument='MNQ',
        source=ROOT/'recovery/bridge-operator-v5/demo/ThesisForge_Research_Demo_v5.pine',
        source_sha256='574530bae8a501f51ca72f4ff9e7f0e731502b90bc293d63b78aec4ae750a97e',
        title='ThesisForge Research Demo v5', symbol='CME_MINI:MNQ1!',
        chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!', interval_label='15 minutes', interval_minutes=15,
        session='RTH', date_from='2025-03-17', date_to='2026-01-02',
        property_values=('50,000', '0.61', 'Per contract', '1', 'Requested price and 1 tick beyond', 'On bar close, On order fill',
                         'High (~28 ticks per bar)', 'One tick'),
        input_combos=('OR_RETEST', '2R'),
        coverage_pattern=re.escape('COVERAGE_RECEIPT PASS tf=15 bars=5174 dates=199 warm=20 eval=179 bad=0'),
        point_value=2.0, display_name='MNQ Opening Range Demo',
        notes='Desktop-control demonstration; look-ahead flagged; never promotion evidence.'),
    'TV-MGC-G1-PARITY-v1': Preset(
        id='TV-MGC-G1-PARITY-v1', kind='engineering_verification', instrument='MGC',
        source=ROOT/'src/research/pine/arca_g1_tv_parity_v1.pine',
        source_sha256='77328ce380b438a5442197f4cbdcda2c768377524b9889946f4024b8e8dd710a',
        title='ARCA G1 TV parity v1', symbol='COMEX:MGC1!',
        chart_ids=('COMEX:MGC1!', 'COMEX_MINI_DL:MGC1!', 'COMEX_MINI:MGC1!'),   # run 97b4a941: TradingView resolves MGC as COMEX_MINI_DL
        symbol_short='MGC1!', interval_label='5 minutes', interval_minutes=5,
        session='ETH', date_from='2024-11-20', date_to='2025-12-31',
        property_values=('50,000', '0.96', 'Per contract'),
        forbidden_property_values=('On order fill',),
        coverage_pattern=r'COVERAGE_RECEIPT PASS sessions=238 atr=238 partial=\d+ expected=238',
        point_value=10.0, parity='src.research.g1_parity', partitions=('warmup', 'development'), search_result='Micro Gold Futures',
        display_name='G1 London Breakout · MGC',
        notes='G1 signal parity vs TF-GOLD-SESSION-G1-v1. Not a trial; G1 stays CLOSED_NO_TIMING_EDGE.'),
    'TV-XAUUSD-G1-CROSSCHECK-v1': Preset(
        id='TV-XAUUSD-G1-CROSSCHECK-v1', kind='research_trial', instrument='XAUUSD',
        source=ROOT/'src/research/pine/arca_g1_xauusd_crosscheck_v1.pine',
        source_sha256='886bc5ec2c371b368509e679809bad2963fc6f2d0e957aed89852e72f488acc0',
        title='ARCA G1 XAUUSD crosscheck v1', symbol='OANDA:XAUUSD',
        chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD', interval_label='5 minutes', interval_minutes=5,
        session='ANY', date_from='2024-11-20', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',),
        coverage_pattern=r'COVERAGE_RECEIPT PASS sessions=242 atr=242 partial=\d+ expected=242',
        point_value=1.0, parity='src.research.g1_xauusd_crosscheck', partitions=('warmup', 'development'),
        display_name='G1 London Breakout · XAUUSD',
        notes='Registered exploratory cross-check (spec src/research/pine/tv_xauusd_g1_crosscheck_v1.spec.json). Signals only; '
              'spot is not a substitute for MGC.'),
    'TV-MNQ-PATTERN-CENSUS-PARITY-v1': Preset(
        id='TV-MNQ-PATTERN-CENSUS-PARITY-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_pattern_census_v2_mnq_run.pine',
        source_sha256='2f331adefc8551c164e6b7e68039d63807787e5e425b88891984f3364d55ca22',
        title='ARCA census run MNQ', symbol='CME_MINI:MNQ1!',
        chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!', interval_label='5 minutes', interval_minutes=5,
        session='RTH', date_from='2025-03-17', date_to='2026-01-01',
        property_values=('50,000',), forbidden_property_values=('On order fill',),
        point_value=2.0, parity='src.research.census_parity_hook', display_name='Pattern Census · MNQ',
        toggles=False, report_timeout=240, export_first_by='2025-03-31',
        notes='Pattern census v2 parity vs the Python reference (TRADINGVIEW_CENSUS_VERIFICATION_RUN_v1.md). Not a trial.'),
    'TV-XAUUSD-PATTERN-CENSUS-PARITY-v1': Preset(
        id='TV-XAUUSD-PATTERN-CENSUS-PARITY-v1', kind='engineering_verification', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_pattern_census_v2_xauusd_run.pine',
        source_sha256='96f2a5347b32de8993d8f47373a290faba2885f6a7c04de5e2ac58141103e04b',
        title='ARCA census run XAUUSD', symbol='OANDA:XAUUSD',
        chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD', interval_label='5 minutes', interval_minutes=5,
        session='ANY', date_from='2025-01-02', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',),
        point_value=1.0, parity='src.research.census_parity_hook_xauusd', partitions=('warmup', 'development'),
        display_name='Pattern Census · XAUUSD', toggles=False, report_timeout=300, export_first_by='2025-01-20',
        notes='Pattern census v2 on OANDA:XAUUSD vs DATA-MASSIVE_FX-XAUUSD-v2 (different spot feeds). Not a trial.'),
    'TV-NQ-HISTORY-PROBE-v1': Preset(
        id='TV-NQ-HISTORY-PROBE-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_history_probe_v1.pine', source_sha256='ef65145e24fdf49a485836d7d1cf82fec63e9d5a036729761719ba448dee3e83',
        title='ARCA history probe v1', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2010-01-04', date_to='2022-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0,
        display_name='History Probe · NQ', toggles=False, report_timeout=240, export_first_by='2022-10-31',
        notes='Coverage only: one marker a month; earliest 5m month before the reserved index windows. Not research.'),
    'TV-XAUUSD-HISTORY-PROBE-v1': Preset(
        id='TV-XAUUSD-HISTORY-PROBE-v1', kind='engineering_verification', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_history_probe_v1.pine', source_sha256='ef65145e24fdf49a485836d7d1cf82fec63e9d5a036729761719ba448dee3e83',
        title='ARCA history probe v1', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2010-01-04', date_to='2026-06-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0,
        display_name='History Probe · XAUUSD', toggles=False, report_timeout=240, export_first_by='2024-12-31',
        notes='Coverage only: one marker a month; protected 2026-H2 excluded by the range and by the script. Not research.'),
    'TV-MNQ-PATTERN-CENSUS-V3-PARITY-v1': Preset(
        id='TV-MNQ-PATTERN-CENSUS-V3-PARITY-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_pattern_census_v3_mnq_run.pine', source_sha256='f871f6cd1e634ad3ef09762cba3688acde8e3f9af43665460ea3f3674fb9d96f',
        title='ARCA census v3 run MNQ', symbol='CME_MINI:MNQ1!',
        chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!', interval_label='5 minutes', interval_minutes=5,
        session='RTH', date_from='2025-03-17', date_to='2026-01-01',
        property_values=('50,000',), forbidden_property_values=('On order fill',),
        point_value=2.0, parity='src.research.census_parity_hook', display_name='Pattern Census v3 · MNQ',
        toggles=False, report_timeout=300, export_first_by='2025-03-31',
        notes='Census v3 verification: unchanged detection, entry/exit closes, random twins re-scored on ARCA bars. Not a trial.'),
    'TV-NQ-PATTERN-CENSUS-V3-C2-v1': Preset(
        id='TV-NQ-PATTERN-CENSUS-V3-C2-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_pattern_census_v3_nq_c2_run.pine', source_sha256='8f1c6f84710f3f9db48ea384accc2531ae75582b86d524024012308ca89ee5c2',
        title='ARCA census v3 run NQ', symbol='CME_MINI:NQ1!',
        chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!', interval_label='5 minutes', interval_minutes=5,
        session='RTH', date_from='2019-11-01', date_to='2022-10-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',),
        point_value=20.0, parity=None, display_name='Pattern Census v3 · NQ confirmation',
        toggles=False, report_timeout=420, export_first_by='2019-11-20',
        notes='C2 confirmation data (registered before the run; spec reports/research/pattern_indicator_c2/nq/spec.json).'),
    'TV-XAUUSD-PATTERN-CENSUS-V3-C2-v1': Preset(
        id='TV-XAUUSD-PATTERN-CENSUS-V3-C2-v1', kind='research_trial', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_pattern_census_v3_xauusd_c2_run.pine', source_sha256='71b47709bec5119d482cbb4ac30985afeafb6a60b1f16c6f263172f7f657e169',
        title='ARCA census v3 run XAUUSD C2', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2015-07-01', date_to='2018-06-28',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0, parity=None,
        display_name='Pattern Census v3 · XAUUSD confirmation', toggles=False, report_timeout=480, export_first_by='2015-07-20',
        notes='C2 confirmation data (registered before the run; spec reports/research/pattern_indicator_c2/xauusd/spec.json).'),
    'TV-MNQ-WEDGE-VALIDATION-PARITY-v1': Preset(
        id='TV-MNQ-WEDGE-VALIDATION-PARITY-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_wedge_validation_v1_mnq_run.pine', source_sha256='6918dce207e350e4cd5c3e025d0f9ff27a2820ab463b2fe771a2ce26103450b3',
        title='ARCA wedge validation run MNQ', symbol='CME_MINI:MNQ1!', chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2026-01-01',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=2.0, parity=None,
        display_name='Wedge Validation · MNQ check', toggles=False, report_timeout=300, export_first_by='2025-04-30',
        notes='Execution-layer verification on consumed MNQ 2025 against the Python mirror. Not a trial.'),
    'TV-NQ-WEDGE-VALIDATION-v1': Preset(
        id='TV-NQ-WEDGE-VALIDATION-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_wedge_validation_v1_nq_run.pine', source_sha256='a1e7e7a2845b5fa68509b23100bd4c63c143231c4ccaf1f4686c2b2411601e3f',
        title='ARCA wedge validation run NQ', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2011-11-21', date_to='2019-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='Wedge Validation · NQ 2011-2019', toggles=False, report_timeout=540, export_first_by='2012-01-31',
        notes='R-primary validation (spec reports/research/wedge_validation_v1/spec.json); runs only after owner approval and registration.'),
    'TV-MNQ-WEDGE-DIAG-0528-v1': Preset(
        id='TV-MNQ-WEDGE-DIAG-0528-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_wedge_validation_v1_diag0528.pine', source_sha256='b9b82c4707123f6f1dca9080eb666386a6141e32d3b40050a6c1eb81629ac2b7',
        title='ARCA wedge diag MNQ 0528', symbol='CME_MINI:MNQ1!', chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2025-05-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=2.0, parity=None,
        display_name='Wedge Diag · MNQ 28 May', toggles=False, report_timeout=240, export_first_by='2025-05-28',
        notes='Why candidate A on 2025-05-28 14:55 was not created in run f06129f0. Not a trial.'),
    'TV-MNQ-H1-GAP-PARITY-v1': Preset(
        id='TV-MNQ-H1-GAP-PARITY-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_h1_overnight_gap_v1_mnq_check.pine', source_sha256='7c088aa7a553f3453e425fd7acfd2ee60c1ad79af43a4b6860319d41e3e01460',
        title='ARCA H1 gap check MNQ', symbol='CME_MINI:MNQ1!', chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2025-03-17', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=2.0, parity=None,
        display_name='H1 Gap · MNQ check', toggles=False, report_timeout=300, export_first_by='2025-03-21',
        notes='H1 execution-layer verification on consumed MNQ 2025 (electronic chart) against the Python mirror. Not a trial.'),
    'TV-NQ-H1-GAP-DISC-A-v1': Preset(
        id='TV-NQ-H1-GAP-DISC-A-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_h1_overnight_gap_v1_nq_disc_a.pine', source_sha256='cdd8ac4ea7d3175d22bad5add8745f93920a6ac3790600b0eaced730fe2f1408',
        title='ARCA H1 gap discovery NQ A', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2019-11-01', date_to='2022-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H1 Gap · NQ discovery A', toggles=False, report_timeout=420, export_first_by='2019-11-08',
        notes='H1 discovery on consumed NQ 2019-11..2022-10 (spec reports/research/h1_overnight_gap_v1/spec.json); runs only after registration.'),
    'TV-NQ-H1-GAP-DISC-B-v1': Preset(
        id='TV-NQ-H1-GAP-DISC-B-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_h1_overnight_gap_v1_nq_disc_b.pine', source_sha256='fc202851768c7f57e54318b1864624f7bdfd92f183d3e97b10ac37723d654fef',
        title='ARCA H1 gap discovery NQ B', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2025-01-02', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H1 Gap · NQ discovery B', toggles=False, report_timeout=300, export_first_by='2025-01-09',
        notes='H1 discovery on consumed NQ 2025 (spec reports/research/h1_overnight_gap_v1/spec.json); runs only after registration.'),
    'TV-NQ-H1-GAP-VALIDATION-v1': Preset(
        id='TV-NQ-H1-GAP-VALIDATION-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_h1_overnight_gap_v1_nq_val.pine', source_sha256='85cab175bc8dd3468e2f5cae5bf802cc2d6213827abfe4899771e2e7f04d5f5f',
        title='ARCA H1 gap validation NQ', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2011-11-21', date_to='2019-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H1 Gap · NQ validation 2011-2019', toggles=False, report_timeout=600, export_first_by='2011-12-02',
        notes='H1 validation of discovery-promoted V3/V4 (spec reports/research/h1_overnight_gap_v1/validation_spec.json); runs only after owner approval and registration.'),
    'TV-MNQ-H2-PARITY-v1': Preset(
        id='TV-MNQ-H2-PARITY-v1', kind='engineering_verification', instrument='MNQ',
        source=ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1_mnq_check.pine', source_sha256='1aa1573077a0fafe05ab6ee5708566491798140957a63a6f70c2efce82f787e9',
        title='ARCA H2 check MNQ', symbol='CME_MINI:MNQ1!', chart_ids=('CME_MINI:MNQ1!', 'CME_MINI_DL:MNQ1!'), symbol_short='MNQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2025-03-17', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=2.0, parity=None,
        display_name='H2 Non-confirmation · MNQ check', toggles=False, report_timeout=300, export_first_by='2025-04-30',
        notes='H2 execution check: MNQ vs MES 2025 against ARCA bindings. Not a trial.'),
    'TV-XAU-H2-PARITY-v1': Preset(
        id='TV-XAU-H2-PARITY-v1', kind='engineering_verification', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1_xau_check.pine', source_sha256='ee0f5d326d28598b97cfe405e8f811b86b1153df96870fbde3741b5f1d692bfd',
        title='ARCA H2 check XAU', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2025-03-02', date_to='2025-04-11',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0, parity=None, partitions=('warmup', 'development'),
        display_name='H2 Non-confirmation · XAU check', toggles=False, report_timeout=300, export_first_by='2025-03-10',
        notes='H2 execution check: XAU vs XAG 2025 against the run bar audit (logic only). Not a trial.'),
    'TV-NQ-H2-DISC-A-v1': Preset(
        id='TV-NQ-H2-DISC-A-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1_nq_disc_a.pine', source_sha256='46869e2995c91229cc23aa16a929122ff12e28854bf48e3a07c85ac3a0579abe',
        title='ARCA H2 discovery NQ A', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2019-11-01', date_to='2022-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H2 Non-confirmation · NQ discovery A', toggles=False, report_timeout=1200, export_first_by='2020-01-31',
        notes='H2 discovery NQ vs ES 2019-11..2022-10 (spec reports/research/h2_nonconfirmation_v1/spec.json); only after registration.'),
    'TV-NQ-H2-DISC-B-v1': Preset(
        id='TV-NQ-H2-DISC-B-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1_nq_disc_b.pine', source_sha256='fbaac41de97e6d2073f355f62f6d6c6c6b63f1f4138f621f006994c7eff69179',
        title='ARCA H2 discovery NQ B', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2025-01-02', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H2 Non-confirmation · NQ discovery B', toggles=False, report_timeout=600, export_first_by='2025-03-31',
        notes='H2 discovery NQ vs ES 2025 (spec reports/research/h2_nonconfirmation_v1/spec.json); only after registration.'),
    'TV-XAU-H2-DISC-v1': Preset(
        id='TV-XAU-H2-DISC-v1', kind='research_trial', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_h2_nonconfirmation_v1_xau_disc.pine', source_sha256='8418fe645ebb0d069edb42c2da2f8d75bf6d9bf4e142a4b04085f4f50b127c6b',
        title='ARCA H2 discovery XAU', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2018-07-01', date_to='2024-06-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0, parity=None,
        display_name='H2 Non-confirmation · XAU discovery', toggles=False, report_timeout=1800, export_first_by='2018-08-31',
        notes='H2 discovery XAU vs XAG 2018-07..2024-06 (spec reports/research/h2_nonconfirmation_v1/spec.json); only after registration.'),
    'TV-XAU-H3-PARITY-v1': Preset(
        id='TV-XAU-H3-PARITY-v1', kind='engineering_verification', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_h3_dxy_lag_v1_xau_check.pine', source_sha256='2ed61e2e35d1cfb6cd38ba9b4b96f049ce949b0ac57d823d68410bec85468f60',
        title='ARCA H3 check XAU', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2025-03-02', date_to='2025-04-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0, parity=None, partitions=('warmup', 'development'),
        display_name='H3 Dollar lag · XAU check', toggles=False, report_timeout=600, export_first_by='2025-03-10',
        notes='H3 execution check: XAU vs DXY 2025 against the run bar audit (logic only). Not a trial.'),
    'TV-XAU-H3-DISC-v1': Preset(
        id='TV-XAU-H3-DISC-v1', kind='research_trial', instrument='XAUUSD',
        source=ROOT/'tradingview/pine/arca_h3_dxy_lag_v1_xau_disc.pine', source_sha256='9d71ff963eacfccbcaa85b32fd199502f9444dfa0e1522526368038fc4d81a94',
        title='ARCA H3 discovery XAU', symbol='OANDA:XAUUSD', chart_ids=('OANDA:XAUUSD',), symbol_short='XAUUSD',
        interval_label='5 minutes', interval_minutes=5, session='ANY', date_from='2018-07-01', date_to='2024-06-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=1.0, parity=None,
        display_name='H3 Dollar lag · XAU discovery', toggles=False, report_timeout=1800, export_first_by='2018-08-31',
        notes='H3 discovery XAU vs DXY 2018-07..2024-06 (spec reports/research/h3_gold_dxy_lag_v1/spec.json); only after registration.'),
    'TV-NQ-D1-PARITY-v1': Preset(
        id='TV-NQ-D1-PARITY-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_d1_longer_v1_nq_check.pine', source_sha256='ca572e433e432299c6a48aca2f131abaa044b9a8c3937f000db116c25877a8d0',
        title='ARCA D1 check NQ', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2024-11-01', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='Longer horizon · NQ daily check', toggles=False, report_timeout=600, export_first_by='2024-11-30',
        notes='H4-H6 execution check: NQ daily 2024-11..2025-12 against the run bar audit (logic only). Not a trial.'),
    'TV-GC-D1-PARITY-v1': Preset(
        id='TV-GC-D1-PARITY-v1', kind='engineering_verification', instrument='GC',
        source=ROOT/'tradingview/pine/arca_d1_longer_v1_gc_check.pine', source_sha256='adcc5b5fd34f7b2600c3ac47c0d6fcdaa74647fdeac931fb4fc785f11012b82f',
        title='ARCA D1 check GC', symbol='COMEX:GC1!', chart_ids=('COMEX:GC1!', 'COMEX_DL:GC1!'), symbol_short='GC1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2024-11-01', date_to='2025-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=100.0, parity=None,
        display_name='Longer horizon · GC daily check', toggles=False, report_timeout=600, export_first_by='2024-11-30',
        notes='H4-H5 execution check: GC daily 2024-11..2025-12 against the run bar audit (logic only). Not a trial.'),
    'TV-NQ-D1-DISC-v1': Preset(
        id='TV-NQ-D1-DISC-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_d1_longer_v1_nq_disc.pine', source_sha256='d31f6fb9d01f3e12613cb98afb281f96cf1eb983dec599b8861b06a8f085464d',
        title='ARCA D1 discovery NQ', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='1999-06-01', date_to='2012-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='Longer horizon · NQ daily discovery', toggles=False, report_timeout=600, export_first_by='2000-03-31',
        notes='H4-H6 discovery NQ 1999-07..2012-12 (spec reports/research/d1_longer_horizon_v1/spec.json); only after registration.'),
    'TV-GC-D1-DISC-v1': Preset(
        id='TV-GC-D1-DISC-v1', kind='research_trial', instrument='GC',
        source=ROOT/'tradingview/pine/arca_d1_longer_v1_gc_disc.pine', source_sha256='ec792381c43f3c8b6af0d4b004adf71d67c697bcd38ad2c61a42ae374fa52b66',
        title='ARCA D1 discovery GC', symbol='COMEX:GC1!', chart_ids=('COMEX:GC1!', 'COMEX_DL:GC1!'), symbol_short='GC1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='1985-01-01', date_to='2007-12-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=100.0, parity=None,
        display_name='Longer horizon · GC daily discovery', toggles=False, report_timeout=600, export_first_by='1990-06-30',
        notes='H4-H5 discovery GC 1990-01..2007-12 (spec reports/research/d1_longer_horizon_v1/spec.json); only after registration.'),
    'TV-NQ-D1-H5-VAL-v1': Preset(
        id='TV-NQ-D1-H5-VAL-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_d1_longer_v1_nq_h5val.pine', source_sha256='4593369e8c1bffa6ef90ba73bb1b7ca2d8edc4b0e521eb5b1ce49ec549bbb332',
        title='ARCA D1 validation NQ H5', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2012-06-01', date_to='2022-10-31',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity=None,
        display_name='H5 Pullback · NQ validation 2013-2022', toggles=False, report_timeout=600, export_first_by='2013-06-30',
        notes='H5-NQ validation 2013-01..2022-10 (spec reports/research/d1_h5_validation_v1/spec.json); only after registration.'),
    'TV-NQ-LD-SELFTEST-v1': Preset(
        id='TV-NQ-LD-SELFTEST-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_selftest_run_v1.pine', source_sha256='697e05330207936796c62e70522e9f64a3bfc76cb44c88b559539652768ede65',
        title='ARCA LD selftest run', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2025-04-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_selftest_hook',
        display_name='Level depletion · self-test', toggles=False, report_timeout=600, export_first_by='2025-04-30',
        notes='Runs the Pine tracker core over embedded synthetic bars against Python expectations; chart data only clocks it. Not a trial.'),
    'TV-NQ-LD-PARITY-1M-v1': Preset(
        id='TV-NQ-LD-PARITY-1M-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq1_parity_run_v1.pine', source_sha256='3405cabacf93763248b94198d36399a7e3f970b7b212f44ff7654e2180b9e9a0',
        title='ARCA LD event log NQ1 parity', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='1 minute', interval_minutes=1, session='RTH', date_from='2025-03-17', date_to='2026-01-02',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_parity1_hook',
        display_name='Level depletion · parity 1m', toggles=False, report_timeout=600, export_first_by='2025-03-31',
        notes='Outcome-blind recorder (CENSUS) vs the Python tracker on consumed NQ development 2025-03-17..2026-01-02. Not a trial.'),
    'TV-NQ-LD-PARITY-5M-v1': Preset(
        id='TV-NQ-LD-PARITY-5M-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq5_parity_run_v1.pine', source_sha256='abec23b40ec5ef9ea60c34a24d136c85d029f7367e8f8503707c5ef214002257',
        title='ARCA LD event log NQ5 parity', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2026-01-02',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_parity5_hook',
        display_name='Level depletion · parity 5m', toggles=False, report_timeout=600, export_first_by='2025-03-31',
        notes='Outcome-blind recorder (CENSUS) vs the Python tracker (5-minute variant) on consumed NQ development. Not a trial.'),
    'TV-NQ-LD-SELFTEST-v2': Preset(
        id='TV-NQ-LD-SELFTEST-v2', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_selftest_run_v2.pine', source_sha256='348708968dbc350d92c39e897bfd90d78e5dbef29b780712eda81a4ef097b974',
        title='ARCA LD selftest v2 run', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2025-04-30',
        property_values=('50,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_selftest_v2_hook',
        display_name='Level depletion · self-test v2 (placebo)', toggles=False, report_timeout=600, export_first_by='2025-04-30',
        notes='TV5-v1 §F step 2: core v2 (B1 placebo levels) vs Python on synthetic scenarios, real and placebo events and labels. The chart only clocks it. Not a trial.'),
    'TV-NQ-LD-PARITY-5M-v2': Preset(
        id='TV-NQ-LD-PARITY-5M-v2', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq5_parity_run_v2.pine', source_sha256='769557ec13fc50bfb0e1da2381f86d4e531c73cbcff66a54f2bebdcd91bc2e09',
        title='ARCA LD event log v2 NQ5 parity', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2026-01-02',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_parity5_v2_hook',
        display_name='Level depletion · parity 5m v2 (placebo)', toggles=False, report_timeout=600, export_first_by='2025-03-31',
        notes='TV5-v1 §F step 2: recorder v2 (CENSUS) vs Python with placebo levels on consumed NQ development 2025-03-17..2026-01-02; real and placebo events must each meet the parity rule. Not a trial.'),
    'TV-NQ-LD-DISCOVERY-5M-v1': Preset(
        id='TV-NQ-LD-DISCOVERY-5M-v1', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq5_discovery_run_v2.pine', source_sha256='a1b7b9e7e965b36b3094027174991b9a0f0895a7ec0838afaf9ec9abd50a958d',
        title='ARCA LD event log v2 NQ5 discovery', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_discovery_hook',
        display_name='Level depletion · TV5 discovery', toggles=False, report_timeout=600, export_first_by='2011-12-31',
        notes='LEVEL-DEPLETION-TV5-v1 discovery trial (H1-H3; 3 trials). Recorder v2 in RESEARCH mode: LD, LP (placebo) and LO records. Run ONLY after the registration exists (scripts/research/level_depletion_tv5_discovery.py --check). Attended only; outside TV-UNATTENDED-AUTH-v2.'),
    'TV-NQ-LD-CENSUS-5M-REPL-v1': Preset(
        id='TV-NQ-LD-CENSUS-5M-REPL-v1', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq5_repl_census_run_v1.pine', source_sha256='e2b8f897b831741664134b0bd2cb9d870447ab47196b88c7bb5008272ee3f4a4',
        title='ARCA LD event log NQ5 replication census', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2019-01-02', date_to='2022-10-21',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_census_repl_hook',
        display_name='Level depletion · replication census 2019-2022', toggles=False, report_timeout=600, export_first_by='2019-05-31',
        notes='LEVEL-DEPLETION-TV5-v1 §F step 1 (owner-approved protocol 2026-11-18): outcome-blind census of the replication sample; records from 2019-05-06 only (2019-01..05 bars warm ATR/terciles; embargo, never scored). Not a trial run; counted in the TV5 budget.'),
    'TV-ES-MOMVOL-CENSUS-SELFTEST-v1': Preset(
        id='TV-ES-MOMVOL-CENSUS-SELFTEST-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_momvol_census_selftest_v1.pine', source_sha256='10f0a99bd55d7a29c6eb4f905147067c0cf9442bb317dbbcabab4c6b826e5e1b',
        title='ARCA MOMVOL census selftest', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2018-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.momvol_census_selftest_hook',
        display_name='Momentum/volume census · self-test', toggles=False, report_timeout=600, export_first_by='2018-12-31',
        notes='MOMVOL-CENSUS-v1 (edge-discovery family A, owner R-2 2026-11-20): Pine census core = Python twin on 40 embedded synthetic '
              'sessions (237 records). The chart only clocks it (one synthetic session per bar, discovery-window dates). Not a trial. Attended only.'),
    'TV-ES-MOMVOL-CENSUS-5M-v1': Preset(
        id='TV-ES-MOMVOL-CENSUS-5M-v1', kind='research_trial', instrument='ES',
        source=ROOT/'tradingview/pine/arca_momvol_census_es5_discovery_v1.pine', source_sha256='409842dd2ad15b819995e9f389ced5b8caecabd9c61816f2b471b04ec7593151',
        title='ARCA MOMVOL census ES5 discovery', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.momvol_census_run_hook',
        display_name='Momentum/volume census · ES 2011-2018', toggles=False, report_timeout=900, export_first_by='2018-12-31',
        notes='MOMVOL-CENSUS-v1 S1+S2 (registered trials MOMVOL-CENSUS-v1-S1/-S2; owner R-2 2026-11-20). 237 aggregate records on '
              '2018-12-17..31 carrier bars; engine never stepped after 2018-12-14. Runs once (launcher guard). Attended only.'),
    'TV-ES-MOMVOL-COVERAGE-5M-v1': Preset(
        id='TV-ES-MOMVOL-COVERAGE-5M-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_momvol_es5_coverage_run_v1.pine', source_sha256='acad978b333288b718ba89ec959130b6d80a6528665365f59bea4dd00e79c27f',
        title='ARCA MOMVOL ES5 coverage log', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2011-11-01', date_to='2022-10-21',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.momvol_es_coverage_hook',
        display_name='Momentum/volume · ES 5m coverage', toggles=False, report_timeout=600, export_first_by='2011-12-31',
        notes='MOMVOL-CONTINUATION-v1 step 0 (owner-approved 2026-11-18): outcome-blind ES coverage, data quality, ATR/cost and signal counts. Not a trial. Attended only; not queued for unattended runs.'),
    'TV-NQ-LD-CENSUS-5M-v2': Preset(
        id='TV-NQ-LD-CENSUS-5M-v2', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_level_depletion_recorder_nq5_census_run_v1.pine', source_sha256='f05b4f740e7ac3e0eec3209d28336480c8ad15a4361aefa80de60a1e90275067',
        title='ARCA LD event log NQ5 census', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.ld_tv_census_hook',
        display_name='Level depletion · census v2 NQ 2011-2018', toggles=False, report_timeout=600, export_first_by='2011-12-31',
        notes='Outcome-blind feasibility census of the TradingView 5m sample under the frozen v2 power rule (no outcome computed). Not a trial; run only after both parity presets pass. v2: session records fixed (v1 run 4f43f54e wrote none: Pine na comparison), result invalid.'),
    'TV-NQ-SX-SELFTEST-v2': Preset(
        id='TV-NQ-SX-SELFTEST-v2', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_selftest_v2.pine', source_sha256='14b33959bab7c584dccb21cd67f69fba460142359a80d31870a8ad4d3abecfed',
        title='ARCA SWEEP-IFVG selftest', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='RTH', date_from='2025-03-17', date_to='2025-04-30',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_selftest_hook',
        display_name='Sweep IFVG · self-test v2', toggles=False, report_timeout=600, export_first_by='2025-04-30',
        notes='MNQ-SWEEP-IFVG-v2-TV (owner 2026-11-18, TradingView only): Pine core = Python twin on embedded synthetic extended-hours sessions. '
              'The chart only clocks it (one synthetic session per bar). Not a trial. Attended only.'),
    'TV-NQ-SX-CENSUS-5M-v2': Preset(
        id='TV-NQ-SX-CENSUS-5M-v2', kind='engineering_verification', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_nq5_census_run_v2.pine', source_sha256='780d3fd648456b0bfb0d29f074a191969e9a9d0c9b0d54764cc04e91912628c3',
        title='ARCA SWEEP-IFVG NQ5 census', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_census_hook',
        display_name='Sweep IFVG · census v2 NQ 2011-2018', toggles=False, report_timeout=600, export_first_by='2011-12-31',
        notes='MNQ-SWEEP-IFVG-v2-TV outcome-blind feasibility census: recorder in CENSUS mode (SS and SG records only; the hook refuses any '
              'outcome record). Extended hours for Asia/London levels. Run only after TV-NQ-SX-SELFTEST-v2 passes. Not a trial; attended only, '
              'not queued for unattended runs.'),
    # MNQ-SWEEP-IFVG-v2-TV registered trial exports (RESEARCH mode). Run ONLY after the registration exists
    # (scripts/research/sweep_ifvg_v2_study.py --check exits 0); the launcher refuses otherwise. Attended only.
    'TV-NQ-SX-DISC-ARMS-5M-v2': Preset(
        id='TV-NQ-SX-DISC-ARMS-5M-v2', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_nq5_discovery_arms_run_v2.pine', source_sha256='8d0aff439c1dbdfde1d0da2a72115807690ba343fffa6e860325bc31a11ea28b',
        title='ARCA SWEEP-IFVG NQ5 discovery arms', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_disc_arms_hook',
        display_name='Sweep IFVG · discovery arms v2', toggles=False, report_timeout=900, export_first_by='2011-12-31',
        notes='Registered trial export: SS, SG and SO records (arms A and B, exits R1/R1.5/R2/LIQ). Integrity check only; analysed once with the other three.'),
    'TV-NQ-SX-DISC-CTRL-5M-v2': Preset(
        id='TV-NQ-SX-DISC-CTRL-5M-v2', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_nq5_discovery_controls_run_v2.pine', source_sha256='68ecc63f8b343ed005d433f0d768928cfac1141acb04a25fa5454f240358ebf1',
        title='ARCA SWEEP-IFVG NQ5 discovery controls', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2011-11-01', date_to='2018-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_disc_controls_hook',
        display_name='Sweep IFVG · discovery controls v2', toggles=False, report_timeout=900, export_first_by='2013-06-30',
        notes='Registered trial export: CG and CO records (matched random long twins, 10 streams per arm). Integrity check only.'),
    'TV-NQ-SX-REPL-ARMS-5M-v2': Preset(
        id='TV-NQ-SX-REPL-ARMS-5M-v2', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_nq5_replication_arms_run_v2.pine', source_sha256='c2623b91d35c1dd6a43e386dfada9fb0972d6b66d28e951afb94e564c1d8f20e',
        title='ARCA SWEEP-IFVG NQ5 replication arms', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2018-03-01', date_to='2022-10-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_repl_arms_hook',
        display_name='Sweep IFVG · replication arms v2', toggles=False, report_timeout=900, export_first_by='2019-01-31',
        notes='Registered trial export, consumed replication window 2019-01-02..2022-10-31 (records only from 2019-01-02; 2018-03..12 bars warm '
              'regimes and the 20-signal control history). Consistency check only, never independent evidence. Integrity check only.'),
    'TV-NQ-SX-REPL-CTRL-5M-v2': Preset(
        id='TV-NQ-SX-REPL-CTRL-5M-v2', kind='research_trial', instrument='NQ',
        source=ROOT/'tradingview/pine/arca_sweep_ifvg_nq5_replication_controls_run_v2.pine', source_sha256='e772e7681a75b8f994a169db7711d6f9a659353436b708b951b332d4edf3ab45',
        title='ARCA SWEEP-IFVG NQ5 replication controls', symbol='CME_MINI:NQ1!', chart_ids=('CME_MINI:NQ1!', 'CME_MINI_DL:NQ1!'), symbol_short='NQ1!',
        interval_label='5 minutes', interval_minutes=5, session='ETH', date_from='2018-03-01', date_to='2022-10-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=20.0, parity='src.research.sweep_ifvg_tv_repl_controls_hook',
        display_name='Sweep IFVG · replication controls v2', toggles=False, report_timeout=900, export_first_by='2019-06-30',
        notes='Registered trial export (replication controls). Integrity check only.'),
    # VOLMAN-INDEX-v2.1 engineering runs (owner 2026-11-19, TradingView first, ES only). Not trials; outcome-blind; attended.
    # Deep Backtesting ranges never touch a sealed date (W1 to 2022-10-31; W2 2024-11-01..2025-12-31).
    'TV-ES-VOLMAN-SELFTEST-v1': Preset(
        id='TV-ES-VOLMAN-SELFTEST-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_volman_selftest_run_v1.pine', source_sha256='089d93105f87fe0a047c436d41f67f76a6dad9300dae0d43f048791900b0a5f8',
        title='ARCA VOLMAN selftest', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2024-11-01', date_to='2025-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.volman_tv_selftest_hook',
        display_name='VOLMAN · self-test v1', toggles=False, report_timeout=600, export_first_by='2025-06-30',
        notes='Pine core = Python twin (src/research/volman_tv.py) on synthetic daily bars generated inside the script, modes W1/E1/E2. '
              'The chart only clocks it. No market data is read. Not a trial.'),
    'TV-ES-VOLMAN-CENSUS-W1-v1': Preset(
        id='TV-ES-VOLMAN-CENSUS-W1-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_volman_census_w1_run_v1.pine', source_sha256='c9cfde568f2d2a1899f2ced0755c4354941b31f98b2695a4e5b59d5ea84df21a',
        title='ARCA VOLMAN census W1', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='1997-01-01', date_to='2022-10-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.volman_tv_census_w1_hook',
        display_name='VOLMAN · census W1 ES daily', toggles=False, report_timeout=600, export_first_by='2012-12-31',
        notes='Outcome-blind: dates and counts only (depth, gaps, rolls, settlement vs last, bar open/close times, MES start). Not a trial.'),
    'TV-ES-VOLMAN-CENSUS-W2-v1': Preset(
        id='TV-ES-VOLMAN-CENSUS-W2-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_volman_census_w2_run_v1.pine', source_sha256='15e9340fc057bbdeb09763f33eadf37c9103fcc25ece8a6528d558534001d06c',
        title='ARCA VOLMAN census W2', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2024-11-01', date_to='2025-12-31',
        property_values=('1,000,000',), forbidden_property_values=('On order fill',), point_value=50.0, parity='src.research.volman_tv_census_w2_hook',
        display_name='VOLMAN · census W2 ES daily', toggles=False, report_timeout=600, export_first_by='2024-12-31',
        notes='Outcome-blind census of the exploratory recent window 2024-11-01..2025-12-31. Not a trial.'),
    # VOLMAN study via the bot (workflow v36 table presets, owner 2026-11-19 "i want the bot to do it all"). The indicator's
    # results are chart tables, captured as screenshots of the TradingView window only. UI-probe first (outcome-free).
    'TV-ES-VOLMAN-UIPROBE-v1': Preset(
        id='TV-ES-VOLMAN-UIPROBE-v1', kind='engineering_verification', instrument='ES',
        source=ROOT/'tradingview/pine/arca_volman_uiprobe_v1.pine', source_sha256='5d4f0b2759c2d55788de6ebb0eb4a7163786897f64de4a8948986ebd79b17d31',
        title='ARCA VOLMAN ui probe v1', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='2024-11-01', date_to='2025-12-31',
        property_values=(), display_name='VOLMAN · ui probe v1', toggles=False, report_timeout=300,
        script_type='Indicator', table_shots=(('P1', 'W1', 1), ('P2', 'W1', 2), ('P3', 'E1', 3), ('P4', 'W1', 4)), capture_settle=20,
        notes='Outcome-free rehearsal of the study automation: same two inputs as the registered study; the table shows only '
              'their values and the chart date span. Verifies Create new > Indicator, own Settings, the dropdown, the page '
              'field and window capture. Not a trial.'),
    'TV-ES-VOLMAN-STUDY-v1': Preset(
        id='TV-ES-VOLMAN-STUDY-v1', kind='research_trial', instrument='ES',
        source=ROOT/'tradingview/pine/arca_volman_study_v1.pine', source_sha256='48d9c563443d8f70ab5e3f9d4fd3d8bd273790b536ad805810cb0b391406ed6f',
        title='ARCA VOLMAN study v1', symbol='CME_MINI:ES1!', chart_ids=('CME_MINI:ES1!', 'CME_MINI_DL:ES1!'), symbol_short='ES1!',
        interval_label='1 day', interval_minutes=1440, session='ANY', date_from='1997-01-01', date_to='2022-10-31',
        property_values=(), display_name='VOLMAN · study v2.1', toggles=False, report_timeout=700,
        script_type='Indicator', capture_settle=45,
        table_shots=(('A1', 'W1', 1), ('A2', 'W1', 2), ('A3', 'W1', 3), ('A4', 'W1', 4),
                     ('B1', 'E1', 1), ('B2', 'E1', 2), ('B3', 'E1', 3), ('B4', 'E1', 4)),
        notes='Registered trials VOLMAN_ES_W1_V2_1 (mode W1, A1-A4) and VOLMAN_ES_W2_V2_1_E1 (mode E1, B1-B4), run once. '
              'date_from/date_to give trial A window; trial B also reads 2024-11-01..2025-12-31 and, under the owner-approved '
              'E1 exception (registry research_decision c32d499e), the 2022-11-01..2024-10-31 last-trade closes for its '
              'estimator only. The launcher refuses unless both are registered with the current files and not yet run.'),
}


RUN_PREFIX = 'ARCA · '
SHARED_LAYOUT = 'ARCA · Research runs'   # the one reused run layout (the operator needs the 'ARCA · ' prefix, >= 14 chars)


def run_names(preset: Preset, started_at: float, home: Path) -> tuple[str, str]:
    """Layout and script name for one run: 'ARCA · <strategy> · <d Mon>', plus ' · 2', ' · 3' for repeats that day, so a
    new script never collides with an earlier one. The 'ARCA · ' prefix is how the operator recognises run tabs."""
    import json
    from datetime import datetime
    base = f"{RUN_PREFIX}{preset.display_name or preset.id} · {datetime.fromtimestamp(started_at).strftime('%-d %b')}"
    taken = set()
    for reg in home.glob('*/registration.json'):
        try:
            r = json.loads(reg.read_text())
            taken.update((r.get('layout_name'), r.get('script_name')))
        except ValueError:
            continue
    name, n = base, 1
    while name in taken:
        n += 1
        name = f'{base} · {n}'
    # Owner 2026-11-18: reuse one layout for every run instead of a new layout per run. The script name stays unique.
    # Workflow v42 gave table presets a fresh layout; v45 withdraws that: a fresh layout opens with TradingView's default
    # light chart, where the table was drawn BEHIND the candles (run 7b490490), so the crop showed chart content. The shared
    # layout (dark, table in front: run b100878d P1) is used again, with earlier probe instances removed first (v45).
    return SHARED_LAYOUT, name


class PresetRefused(ValueError):
    pass


def get(preset_id: str) -> Preset:
    """Return a registered preset after its source and date window are re-verified; refuse otherwise."""
    p = PRESETS.get(preset_id)
    if p is None:
        raise PresetRefused(f'Unregistered native preset {preset_id!r}')
    if hashlib.sha256(p.source.read_bytes()).hexdigest() != p.source_sha256:
        raise PresetRefused(f'{preset_id}: registered Pine source changed')
    a, b = date.fromisoformat(p.date_from), date.fromisoformat(p.date_to)
    from src.data_acquisition import protected
    protected.assert_permitted(p.instrument, a, b)
    if p.partitions:
        from src.backtest.gold import specs
        d = a
        while d <= b:
            part = specs.partition_of(d.isoformat())
            if part is not None and part not in p.partitions:     # None: no session that day (weekend, holiday)
                raise PresetRefused(f'{preset_id}: {d} is in partition {part!r}; allowed {p.partitions}')
            d += timedelta(days=1)
    return p
