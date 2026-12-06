"""演示与测试共用的造数入口：从空目录重建完整工作区。

两个工作区
----------
calc_demo/        里程计算五连场景（重叠去重、维修排除、更正、恢复、追溯）
disclosure_demo/  披露授权场景（受托模式出报告 -> 明细授权撤回 -> 见证模式）
"""

from __future__ import annotations

import os

from .authority import (
    AirportConfig,
    AuditorAccess,
    CoordinateSet,
    Grant,
    GrantKind,
    MergerContract,
    Registry,
    ReportingPeriod,
    TrusteeSeat,
    WitnessRecord,
)
from .blocks import BlockStore
from .model import Label

FLIGHT = "CAX-7788"
SEGMENT = "SEG-MAIN-1"
AIRPORT = "HGH"
CARRIER_A = "CARRIER-A"
CARRIER_B = "CARRIER-B"
TRUSTEE = "TRUSTEE-1"
AUDITOR = "AUDITOR-1"
CSET = "CSET-SHARED-1"

# 五连场景的出证/生效日期
D_FIRST = "2026-01-20"
D_CORRECTED = "2026-02-05"
D_RESTORED = "2026-03-10"
D_AFTER_AUTH = "2026-03-15"

# 披露场景日期
D_TRUSTEE_REPORT = "2026-04-10"
GRANT_DETAIL_UNTIL = "2026-05-01"
COORD_APPROVED_AT = "2026-05-02"
WITNESS_EFFECTIVE = "2026-05-02"
D_AFTER_REVOKE = "2026-05-10"


def _base_registry(contract_from: str = "2026-01-01",
                   period_end: str = "2026-06-30",
                   periods: list[ReportingPeriod] | None = None) -> Registry:
    if periods is None:
        periods = [ReportingPeriod("P-2026H1", "2026-01-01", period_end)]
    return Registry(
        airports={
            AIRPORT: AirportConfig(
                airport_id=AIRPORT, disclosure_grain="station-level",
                org_merge_approved_at="2025-12-15", periods=periods)
        },
        contracts=[MergerContract(
            contract_id="MC-1", flight=FLIGHT,
            parties=(CARRIER_A, CARRIER_B), auth_from=contract_from)],
        grants=[
            Grant(grant_id="G-A-DETAIL", reporter=CARRIER_A,
                  kind=GrantKind.DETAIL, valid_from="2026-01-01",
                  valid_to=None),
            Grant(grant_id="G-B-DETAIL", reporter=CARRIER_B,
                  kind=GrantKind.DETAIL, valid_from="2026-01-01",
                  valid_to=None),
        ],
        coordinate_sets={},
        trustee=TrusteeSeat(trustee_id=TRUSTEE),
        auditors=[],
    )


def build_calculation_demo(store_dir: str) -> dict:
    """五连场景的固定小区块源头 + 注册表。返回关键片编号供测试引用。"""
    os.makedirs(store_dir, exist_ok=True)
    store = BlockStore.create(store_dir, max_pieces_per_block=2)

    p_a = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=0, end_km=80,
        label=Label.OFFICIAL, reporter=CARRIER_A, order_no="OA-100",
        effective_from="2026-01-05", signature="sig-A-100")
    p_b = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=60, end_km=100,
        label=Label.OFFICIAL, reporter=CARRIER_B, order_no="OB-200",
        effective_from="2026-01-06", signature="sig-B-200")
    p_maint = store.append_piece(
        flight=FLIGHT, segment=SEG_MAINT, start_km=90, end_km=95,
        label=Label.MAINTENANCE, reporter=CARRIER_A, order_no="OA-101",
        effective_from="2026-01-07", signature="sig-A-101")
    # 更正：只把乙的有效里程片改成 60-80（全部落入甲的 0-80）
    p_b_fix = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=60, end_km=80,
        label=Label.OFFICIAL, reporter=CARRIER_B, order_no="OB-200",
        effective_from="2026-02-01", signature="sig-B-200-R1",
        supersedes=p_b.piece_id)
    # 恢复原两片：乙重新申报 60-100，替代更正片
    p_b_restore = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=60, end_km=100,
        label=Label.OFFICIAL, reporter=CARRIER_B, order_no="OB-200",
        effective_from="2026-03-01", signature="sig-B-200-R2",
        supersedes=p_b_fix.piece_id)

    registry = _base_registry(periods=[
        ReportingPeriod("P-2026Q1", "2026-01-01", "2026-03-31")])
    registry.save(os.path.join(store_dir, "registry.json"))
    return {"p_a": p_a.piece_id, "p_b": p_b.piece_id,
            "p_maint": p_maint.piece_id, "p_b_fix": p_b_fix.piece_id,
            "p_b_restore": p_b_restore.piece_id}


SEG_MAINT = "SEG-MAINT-9"


def build_disclosure_demo(store_dir: str) -> dict:
    """披露授权场景：先受托模式，后撤回明细授权，改用区间见证。"""
    os.makedirs(store_dir, exist_ok=True)
    store = BlockStore.create(store_dir, max_pieces_per_block=2)
    p_a = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=0, end_km=80,
        label=Label.OFFICIAL, reporter=CARRIER_A, order_no="OA-100",
        effective_from="2026-01-05", signature="sig-A-100")
    p_b = store.append_piece(
        flight=FLIGHT, segment=SEGMENT, start_km=60, end_km=100,
        label=Label.OFFICIAL, reporter=CARRIER_B, order_no="OB-200",
        effective_from="2026-01-06", signature="sig-B-200")
    store.append_piece(
        flight=FLIGHT, segment=SEG_MAINT, start_km=90, end_km=95,
        label=Label.MAINTENANCE, reporter=CARRIER_A, order_no="OA-101",
        effective_from="2026-01-07", signature="sig-A-101")

    registry = _base_registry(periods=[
        ReportingPeriod("P-2026Q1", "2026-01-01", "2026-03-31"),
        ReportingPeriod("P-2026Q2", "2026-04-01", "2026-06-30")])
    # 明细授权带明确失效日：模拟“撤回向受托席提供完整明细的新增授权”
    registry.grants = [
        Grant(grant_id="G-A-DETAIL", reporter=CARRIER_A,
              kind=GrantKind.DETAIL, valid_from="2026-01-01",
              valid_to=GRANT_DETAIL_UNTIL),
        Grant(grant_id="G-B-DETAIL", reporter=CARRIER_B,
              kind=GrantKind.DETAIL, valid_from="2026-01-01",
              valid_to=GRANT_DETAIL_UNTIL),
        Grant(grant_id="G-A-WIT", reporter=CARRIER_A,
              kind=GrantKind.WITNESS, valid_from=WITNESS_EFFECTIVE,
              valid_to=None, coordinate_set_id=CSET),
        Grant(grant_id="G-B-WIT", reporter=CARRIER_B,
              kind=GrantKind.WITNESS, valid_from=WITNESS_EFFECTIVE,
              valid_to=None, coordinate_set_id=CSET),
    ]
    registry.coordinate_sets = {
        CSET: CoordinateSet(coordinate_set_id=CSET, flight=FLIGHT,
                            parties=(CARRIER_A, CARRIER_B),
                            approved_at=COORD_APPROVED_AT),
        # 一段共同单位尚未核准：用于门控测试（见 tests）
        "CSET-PENDING": CoordinateSet(
            coordinate_set_id="CSET-PENDING", flight=FLIGHT,
            parties=(CARRIER_A, CARRIER_B), approved_at=None),
    }
    registry.auditors = [
        AuditorAccess(auditor_id=AUDITOR, reporter=CARRIER_A,
                      valid_from="2026-01-01", valid_to=None)
    ]
    registry.witnesses = [
        WitnessRecord(witness_id="WIT-A-1", flight=FLIGHT,
                      reporter=CARRIER_A, segment=SEGMENT, start_km=0,
                      end_km=80, coordinate_set_id=CSET,
                      signature="wit-A", effective_from=WITNESS_EFFECTIVE),
        WitnessRecord(witness_id="WIT-B-1", flight=FLIGHT,
                      reporter=CARRIER_B, segment=SEGMENT, start_km=60,
                      end_km=100, coordinate_set_id=CSET,
                      signature="wit-B", effective_from=WITNESS_EFFECTIVE),
    ]
    registry.save(os.path.join(store_dir, "registry.json"))
    return {"p_a": p_a.piece_id, "p_b": p_b.piece_id}


# ---------------------------------------------------------------- 刻度台场景
CAL_FLIGHT = "CAL-7788"
CAL_COORD_APPROVED_AT = "2026-09-28"
CAL_WITNESS_EFFECTIVE = "2026-09-28"
D_CLASS = "2026-10-05"          # 本班上课日
D_NEXT = "2026-10-12"           # 下节开放实验日
CAL_BENCH = "BENCH-A"
CAL_BATCH = "BATCH-101"

# 默认来源：两段见证之间有一段无见证空隙 50-60，用于区分宽量程与精校。
CAL_SEGMENT_A = (0, 50)
CAL_SEGMENT_B = (60, 100)
CAL_NARROW_SEGMENT = (0, 50)    # 合法但覆盖更窄的版本


def build_calibration_demo(store_dir: str) -> dict:
    """刻度台场景：合成航程作参照标尺，校台标定、课堂验收与开放实验。

    默认来源在共认坐标上留出一段无见证空隙（50-60）：宽量程可跨空隙覆盖
    外包络 0-100，精校只能落在连续见证段 0-50。校台自 ``D_NEXT`` 前一天
    起停用，故全部需要的证必须在本班当节签出。
    """
    os.makedirs(store_dir, exist_ok=True)
    store = BlockStore.create(store_dir, max_pieces_per_block=2)

    registry = Registry(
        airports={
            AIRPORT: AirportConfig(
                airport_id=AIRPORT, disclosure_grain="station-level",
                org_merge_approved_at="2025-12-15",
                periods=[ReportingPeriod("P-2026Q4", "2026-10-01",
                                         "2026-12-31")])
        },
        contracts=[MergerContract(
            contract_id="MC-CAL", flight=CAL_FLIGHT,
            parties=(CARRIER_A, CARRIER_B), auth_from="2026-09-01")],
        grants=[
            Grant(grant_id="G-A-WIT-CAL", reporter=CARRIER_A,
                  kind=GrantKind.WITNESS, valid_from=CAL_WITNESS_EFFECTIVE,
                  valid_to=None, coordinate_set_id=CSET),
            Grant(grant_id="G-B-WIT-CAL", reporter=CARRIER_B,
                  kind=GrantKind.WITNESS, valid_from=CAL_WITNESS_EFFECTIVE,
                  valid_to=None, coordinate_set_id=CSET),
        ],
        coordinate_sets={
            CSET: CoordinateSet(coordinate_set_id=CSET, flight=CAL_FLIGHT,
                                parties=(CARRIER_A, CARRIER_B),
                                approved_at=CAL_COORD_APPROVED_AT)},
        trustee=TrusteeSeat(trustee_id=TRUSTEE),
        witnesses=_cal_witnesses(CAL_SEGMENT_A, CAL_SEGMENT_B),
    )
    registry.save(os.path.join(store_dir, "registry.json"))
    return {"flight": CAL_FLIGHT, "bench": CAL_BENCH, "batch": CAL_BATCH}


def _cal_witnesses(seg_a: tuple[int, int],
                   seg_b: tuple[int, int]) -> list[WitnessRecord]:
    return [
        WitnessRecord(witness_id="WIT-CAL-A", flight=CAL_FLIGHT,
                      reporter=CARRIER_A, segment=SEGMENT, start_km=seg_a[0],
                      end_km=seg_a[1], coordinate_set_id=CSET,
                      signature="wit-cal-A",
                      effective_from=CAL_WITNESS_EFFECTIVE),
        WitnessRecord(witness_id="WIT-CAL-B", flight=CAL_FLIGHT,
                      reporter=CARRIER_B, segment=SEGMENT, start_km=seg_b[0],
                      end_km=seg_b[1], coordinate_set_id=CSET,
                      signature="wit-cal-B",
                      effective_from=CAL_WITNESS_EFFECTIVE),
    ]


def set_calibration_source(store_dir: str, seg_a: tuple[int, int],
                           seg_b: tuple[int, int]) -> dict:
    """换来源：改写登记见证覆盖（仍由双方见证、坐标已核准，故合法）。

    用于"保持校台不变、把来源换成合法但更窄版本"的可观察对照。
    """
    path = os.path.join(store_dir, "registry.json")
    registry = Registry.load(path)
    registry.witnesses = _cal_witnesses(seg_a, seg_b)
    registry.save(path)
    return {"segment_a": seg_a, "segment_b": seg_b}


def setup_calibration_lab(store_dir: str, *, temperature_c: float = 2.0,
                          resolution_km: float = 0.10,
                          decommissioned_from: str = "2026-10-06"
                          ) -> "BenchLab":
    """在造好的场景上登记仪器批次、读数与校台条件。"""
    from .calibration import (Bench, BenchLab, InstrumentBatch,
                              InstrumentReadings)

    lab = BenchLab(store_dir)
    lab.register_batch(InstrumentBatch(
        batch_id=CAL_BATCH, instruments=("INSTR-1", "INSTR-2", "INSTR-3")))
    lab.register_readings(InstrumentReadings(
        batch_id=CAL_BATCH, zero_error_km=0.02, repeatability_km=0.03))
    lab.register_bench(Bench(
        bench_id=CAL_BENCH, span_capacity_km=100, temperature_c=temperature_c,
        resolution_km=resolution_km, decommissioned_from=decommissioned_from))
    return lab


def calibration_experiments() -> dict:
    """本班与下节两个开放实验的验收条件。

    - ``class_short_mid``：本班只读中间一小段，任一种证都可（allowed 两者）。
    - ``open_wide_span``：下节需要超出短段量程，只认宽量程证。
    - ``open_fine_short``：下节必须有短段精校等级，只认精校证。

    精度要求对着基线条件（温差 2°C、分辨率 0.10）设定：本班要求 0.50，
    两种证的保守上界（精校 0.22 / 宽量程 0.47）都在其内；下节宽量程实验
    要求 0.60（宽量程 0.47 合格），精校实验要求 0.30（精校 0.22 合格）。
    """
    from .calibration import ExperimentSpec, Precision

    return {
        "class_short_mid": ExperimentSpec(
            name="class_short_mid", start_km=20, end_km=30,
            required_accuracy_km=0.50, needs_beyond_short_span=False,
            requires_fine=False,
            allowed_kinds=(Precision.FINE, Precision.WIDE)),
        "open_wide_span": ExperimentSpec(
            name="open_wide_span", start_km=0, end_km=100,
            required_accuracy_km=0.60, needs_beyond_short_span=True,
            requires_fine=False, allowed_kinds=(Precision.WIDE,)),
        "open_fine_short": ExperimentSpec(
            name="open_fine_short", start_km=10, end_km=40,
            required_accuracy_km=0.30, needs_beyond_short_span=False,
            requires_fine=True, allowed_kinds=(Precision.FINE,)),
    }
