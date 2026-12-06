"""实验室刻度台：把交通链签出的合成航程当作参照标尺。

职责
----
1. 从**当日真实出证材料**（归集站按共认坐标签出的区间见证报告）读取可覆盖
   区间，而不是凭空假定整段量程。凭证的有效跨度永远是"实际签发"的函数。
2. 在刻度台上做一次标定，签发一份对**某批仪器、某个量程、某种精度**有效
   的证：
   - ``wide-range`` 宽量程：覆盖见证材料的外包络，可跨过没有见证的空隙，
     精度较粗；
   - ``precision`` 精校：只落在**某一段连续有见证**的区间内；分段无见证的
     跨度不能拼成精校量程（跨空隙直接拒绝）。
3. 维护仪器的空载回零、重复测量偏差，以及校台的场地温差与可用分辨率。
   一台校台同一时刻只能分配给一组。
4. 课堂验收走同一入口：按证的量程/精度和**当前**校台/仪器条件保守算出误差
   上界，合格才落下可被前台接纳的测量记录；不合格给出可观察的拒绝理由。
   因此保持校台条件不变而换来源、或只改温差/分辨率，都会在同一入口表现为
   可见的合格/不合格变化。
5. 证书按版本族保存来源绑定，并把**签发当刻**的保守误差上界冻结进证书，
   供本节停用校台之后的开放实验做只读查验；每条测量记录钉住当时的证书
   编号，旧实验始终按**当时那张证**找回，不会因为后来换来源或改签而读错。

校准点怎样取
------------
- 精校：取来源中**最长的一段连续见证区间**两端为校准点；若指定跨度，该跨度
  必须完整落在一个单段内，否则视为跨过无见证空隙而拒绝。
- 宽量程：取所有见证段外包络两端为校准点；允许中间存在无见证空隙，证书
  覆盖整个外包络，但在来源段中保留实际见证段以便复核。

保守误差刻画
------------
误差上界取各项最坏值的**线性求和**（不取均方，宁可偏保守）::

    bound = 源精度 + 空载回零 + 重复测量偏差
            + |场地温差| × TEMP_COEFF + 可用分辨率

分辨率项取整个步长（实际量化误差至多半步），是有意保守的上界。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from enum import Enum

# ---------------------------------------------------------------- 精度策略常量
FINE_SOURCE_ACCURACY_KM = 0.05     # 精校证的源精度
WIDE_SOURCE_ACCURACY_KM = 0.30     # 宽量程证的源精度（较粗）
TEMP_COEFF_KM_PER_C = 0.01         # 每 1°C 场地温差贡献的保守误差

LAB_FILE = "lab.json"

# ---------------------------------------------------------------- 拒绝原因
NOT_COVERED = "cert-range-does-not-cover-experiment"
BATCH_MISMATCH = "instrument-batch-mismatch"
BATCH_UNKNOWN = "instrument-batch-not-registered"
BENCH_UNKNOWN = "bench-not-registered"
ACCURACY_EXCEEDED = "conservative-error-exceeds-required-accuracy"
RESIDUAL_EXCEEDED = "measurement-residual-exceeds-required-accuracy"
KIND_NOT_ACCEPTED = "cert-kind-not-accepted-by-experiment"
BENCH_DECOMMISSIONED = "bench-decommissioned-second-calibration-forbidden"
BENCH_ASSIGNED = "bench-already-assigned-to-another-group"
FINE_SPAN_TOO_WIDE = "fine-span-exceeds-bench-capacity"
WIDE_SPAN_TOO_WIDE = "wide-span-exceeds-bench-capacity"
FINE_SPAN_GAPPED = "fine-span-crosses-unwitnessed-gap"
SOURCE_NOT_WITNESSED = "source-has-no-witness-coverage"


class LabError(RuntimeError):
    """刻度台业务拒绝：带一个稳定原因码，供入口回传与回查。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class Precision(str, Enum):
    """证书精度等级：精校（只认连续短段）vs 宽量程（可跨无见证空隙）。"""

    FINE = "precision"
    WIDE = "wide-range"


# ---------------------------------------------------------------- 数据模型
@dataclass(frozen=True, slots=True)
class InstrumentBatch:
    """一批被证书覆盖的仪器。验收时必须与证书注明的批次一致。"""

    batch_id: str
    instruments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Bench:
    """刻度台：场地温差与可用分辨率随课次变化；同一时刻只属一组。"""

    bench_id: str
    span_capacity_km: int
    temperature_c: float
    resolution_km: float
    assigned_group: str | None = None
    decommissioned_from: str | None = None


@dataclass(frozen=True, slots=True)
class InstrumentReadings:
    """仪器侧两项保守误差：空载回零与重复测量偏差（各取最坏值）。"""

    batch_id: str
    zero_error_km: float
    repeatability_km: float


@dataclass(frozen=True, slots=True)
class InstrumentCalibration:
    """一次标定签出的证：注明对哪批仪器、哪个量程、何种精度有效。"""

    cert_id: str
    family: str
    version: int
    kind: Precision
    batch: str
    start_km: int
    end_km: int
    accuracy_km: float
    certified_bound_km: float           # 签发当刻冻结的保守误差上界
    source_report_id: str
    source_witness_refs: tuple[str, ...]
    source_segments: tuple[tuple[int, int], ...]
    supersedes_cert: str | None
    issued_on: str

    @property
    def span_km(self) -> int:
        return self.end_km - self.start_km

    def to_dict(self) -> dict:
        return {
            "cert_id": self.cert_id, "family": self.family,
            "version": self.version, "kind": self.kind.value,
            "batch": self.batch, "range_km": [self.start_km, self.end_km],
            "span_km": self.span_km, "accuracy_km": self.accuracy_km,
            "certified_bound_km": self.certified_bound_km,
            "source_report_id": self.source_report_id,
            "source_witness_refs": list(self.source_witness_refs),
            "source_segments": [list(s) for s in self.source_segments],
            "supersedes_cert": self.supersedes_cert,
            "issued_on": self.issued_on,
        }


@dataclass(frozen=True, slots=True)
class ExperimentSpec:
    """课程实验的验收条件：跨度 + 精度 + 可接受的证种类。"""

    name: str
    start_km: int
    end_km: int
    required_accuracy_km: float
    needs_beyond_short_span: bool
    requires_fine: bool
    allowed_kinds: tuple[Precision, ...]

    @property
    def length_km(self) -> int:
        return self.end_km - self.start_km


@dataclass(frozen=True, slots=True)
class Acceptance:
    """课堂验收 / 开放实验查验的结果。"""

    accepted: bool
    cert_id: str
    experiment: str
    required_accuracy_km: float
    bounds: tuple[int, int]
    measured_km: float | None
    error_bound_km: float
    residual_km: float | None
    reason: str | None
    detail: str

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted, "cert_id": self.cert_id,
            "experiment": self.experiment,
            "required_accuracy_km": self.required_accuracy_km,
            "bounds": list(self.bounds),
            "measured_km": None if self.measured_km is None
            else round(self.measured_km, 3),
            "error_bound_km": round(self.error_bound_km, 3),
            "residual_km": None if self.residual_km is None
            else round(self.residual_km, 3),
            "reason": self.reason, "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class SourceCertificate:
    """从当日真实出证材料截取出来的可覆盖区间（尚未标定签认）。"""

    report_id: str
    issue_date: str
    witness_refs: tuple[str, ...]
    segments: tuple[tuple[int, int], ...]

    @property
    def envelope(self) -> tuple[int, int]:
        return min(s for s, _ in self.segments), max(e for _, e in self.segments)


class BenchLab:
    """有状态的刻度台工作区：仪器读数、校台条件、证书与测量记录。"""

    def __init__(self, store_dir: str):
        self.store_dir = store_dir
        self.path = os.path.join(store_dir, LAB_FILE)
        self._state: dict = {"batches": [], "readings": {}, "benches": {},
                             "certs": {}, "measurements": []}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                self._state = json.load(fh)

    def _save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._state, fh, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------ 登记
    def register_batch(self, batch: InstrumentBatch) -> None:
        self._state["batches"] = [
            b for b in self._state["batches"] if b["batch_id"] != batch.batch_id]
        self._state["batches"].append(
            {"batch_id": batch.batch_id, "instruments": list(batch.instruments)})
        self._save()

    def register_readings(self, readings: InstrumentReadings) -> None:
        self._state["readings"][readings.batch_id] = {
            "zero_error_km": readings.zero_error_km,
            "repeatability_km": readings.repeatability_km}
        self._save()

    def register_bench(self, bench: Bench) -> None:
        self._state["benches"][bench.bench_id] = {
            "span_capacity_km": bench.span_capacity_km,
            "temperature_c": bench.temperature_c,
            "resolution_km": bench.resolution_km,
            "assigned_group": bench.assigned_group,
            "decommissioned_from": bench.decommissioned_from}
        self._save()

    def update_bench(self, bench_id: str, **changes) -> Bench:
        raw = dict(self._state["benches"][bench_id])
        raw.update(changes)
        self._state["benches"][bench_id] = raw
        self._save()
        return self.bench(bench_id)

    def assign_bench(self, bench_id: str, group: str) -> Bench:
        """把校台分配给唯一一组；已被别的组占用则拒绝。"""
        bench = self.bench(bench_id)
        if bench.assigned_group is not None and bench.assigned_group != group:
            raise LabError(BENCH_ASSIGNED,
                           f"{bench_id} 已分配给 {bench.assigned_group}")
        return self.update_bench(bench_id, assigned_group=group)

    def bench(self, bench_id: str) -> Bench:
        raw = self._state["benches"][bench_id]
        return Bench(bench_id=bench_id, **raw)

    def readings(self, batch_id: str) -> InstrumentReadings:
        raw = self._state["readings"][batch_id]
        return InstrumentReadings(batch_id=batch_id, **raw)

    # ------------------------------------------------------------ 读取当日来源
    def read_source(self, certifier, *, flight: str, airport_id: str,
                    date: str) -> SourceCertificate:
        """从当日真实出证材料读出可覆盖区间；无见证段不进入来源。

        只接受见证模式的出证——合成参照标尺是共认坐标上的截取区间。
        """
        from .station import WITNESS_MODE

        outcome = certifier.submit_merge(
            flight=flight, airport_id=airport_id, request_date=date,
            mode=WITNESS_MODE)
        if not hasattr(outcome, "report_id"):
            raise LabError(SOURCE_NOT_WITNESSED,
                           f"{date} 未能签出见证材料：{outcome.reason}")
        raw = _load_report(certifier.store_dir, outcome.report_id)
        segments = [
            (int(s["start_km"]), int(s["end_km"]))
            for s in raw["station_detail"]["segments"]
            if s["source_kind"] == "witness"]
        if not segments:
            raise LabError(SOURCE_NOT_WITNESSED,
                           f"{outcome.report_id} 不含任何见证段")
        return SourceCertificate(
            report_id=raw["report_id"], issue_date=raw["issue_date"],
            witness_refs=tuple(raw["witness_refs"]), segments=tuple(segments))

    # ------------------------------------------------------------ 签发证书
    def issue_certificate(self, source: SourceCertificate, *, kind: Precision,
                          batch_id: str, bench_id: str, as_of: str,
                          span: tuple[int, int] | None = None
                          ) -> InstrumentCalibration:
        """实际签发一份证，注明有效批次、量程与精度并绑定来源。"""
        if bench_id not in self._state["benches"]:
            raise LabError(BENCH_UNKNOWN, f"校台 {bench_id} 未登记")
        bench = self.bench(bench_id)
        if bench.decommissioned_from is not None \
                and bench.decommissioned_from <= as_of:
            raise LabError(BENCH_DECOMMISSIONED,
                           f"{bench_id} 自 {bench.decommissioned_from} 停用，"
                           "本节之后不得再做第二套标定")
        if batch_id not in self._state["readings"]:
            raise LabError(BATCH_UNKNOWN, f"批次 {batch_id} 未登记读数")

        if kind is Precision.FINE:
            lo, hi = self._fine_span(source, span) \
                if span is not None else self._longest_contiguous(source)
            if hi - lo > bench.span_capacity_km:
                raise LabError(FINE_SPAN_TOO_WIDE,
                               f"精校跨度 {hi - lo} > 台架 {bench.span_capacity_km}")
            accuracy = FINE_SOURCE_ACCURACY_KM
        else:
            env_lo, env_hi = source.envelope
            lo, hi = (env_lo, env_hi) if span is None else span
            if not (env_lo <= lo and hi <= env_hi and hi > lo):
                raise LabError(NOT_COVERED,
                               f"跨度 {lo}..{hi} 不在来源外包络 "
                               f"{env_lo}..{env_hi}")
            if hi - lo > bench.span_capacity_km:
                raise LabError(WIDE_SPAN_TOO_WIDE,
                               f"宽量程跨度 {hi - lo} > 台架 "
                               f"{bench.span_capacity_km}")
            accuracy = WIDE_SOURCE_ACCURACY_KM

        cert_no = self._next_cert_version(batch_id, kind)
        cert = InstrumentCalibration(
            cert_id=cert_no[0], family=cert_no[1], version=cert_no[2],
            kind=kind, batch=batch_id, start_km=lo, end_km=hi,
            accuracy_km=accuracy,
            certified_bound_km=self._bound_with(batch_id, bench, accuracy),
            source_report_id=source.report_id,
            source_witness_refs=source.witness_refs,
            source_segments=tuple(source.segments),
            supersedes_cert=cert_no[3], issued_on=as_of)
        self._state["certs"][cert.cert_id] = cert.to_dict()
        self._save()
        return cert

    @staticmethod
    def _longest_contiguous(source: SourceCertificate) -> tuple[int, int]:
        return max(source.segments, key=lambda s: s[1] - s[0])

    @staticmethod
    def _fine_span(source: SourceCertificate, span: tuple[int, int]
                   ) -> tuple[int, int]:
        """指定精校跨度必须完整落在一个连续见证段内。"""
        lo, hi = span
        for s, e in source.segments:
            if s <= lo and hi <= e and hi > lo:
                return lo, hi
        raise LabError(FINE_SPAN_GAPPED,
                       f"精校跨度 {lo}..{hi} 跨过无见证空隙或不在单段内")

    def _next_cert_version(self, batch_id: str, kind: Precision
                           ) -> tuple[str, str, int, str | None]:
        family = f"CAL-{batch_id}-{kind.value}".upper().replace("_", "-")
        versions = [c for c in self._state["certs"].values()
                    if c["family"] == family]
        version = len(versions) + 1
        prior = versions[-1]["cert_id"] if versions else None
        return f"{family}-{version:03d}", family, version, prior

    # ------------------------------------------------------------ 证书查询
    def certificate(self, cert_id: str) -> InstrumentCalibration:
        raw = self._state["certs"][cert_id]
        return InstrumentCalibration(
            cert_id=raw["cert_id"], family=raw["family"], version=raw["version"],
            kind=Precision(raw["kind"]), batch=raw["batch"],
            start_km=raw["range_km"][0], end_km=raw["range_km"][1],
            accuracy_km=raw["accuracy_km"],
            certified_bound_km=raw["certified_bound_km"],
            source_report_id=raw["source_report_id"],
            source_witness_refs=tuple(raw["source_witness_refs"]),
            source_segments=tuple(tuple(s) for s in raw["source_segments"]),
            supersedes_cert=raw["supersedes_cert"], issued_on=raw["issued_on"])

    def active_cert(self, batch_id: str, kind: Precision, as_of: str
                    ) -> InstrumentCalibration | None:
        """在 as_of 当日该批次该种类的最新一版证；避免后来读错证。"""
        family = f"CAL-{batch_id}-{kind.value}".upper().replace("_", "-")
        candidates = [
            self.certificate(c["cert_id"])
            for c in self._state["certs"].values()
            if c["family"] == family and c["issued_on"] <= as_of]
        return max(candidates, key=lambda c: c.version) if candidates else None

    def certificates_active_on(self, as_of: str,
                               batch_id: str | None = None
                               ) -> list[InstrumentCalibration]:
        """列出在 as_of 当日已签发生效的全部证书（可按批次过滤）。"""
        return [
            self.certificate(c["cert_id"])
            for c in self._state["certs"].values()
            if c["issued_on"] <= as_of
            and (batch_id is None or c["batch"] == batch_id)]

    # ------------------------------------------------------------ 保守误差
    def _bound_with(self, batch_id: str, bench: Bench, accuracy: float) -> float:
        readings = self.readings(batch_id)
        return (accuracy
                + readings.zero_error_km
                + readings.repeatability_km
                + abs(bench.temperature_c) * TEMP_COEFF_KM_PER_C
                + bench.resolution_km)

    def error_bound(self, cert: InstrumentCalibration, bench_id: str) -> float:
        """证书 + **当前**校台/仪器条件的最坏情况误差上界（线性求和）。"""
        return self._bound_with(cert.batch, self.bench(bench_id),
                                cert.accuracy_km)

    def error_terms(self, cert: InstrumentCalibration, bench_id: str) -> dict:
        """把上界拆成各项，便于入口解释"哪一项把误差推过线"。"""
        bench = self.bench(bench_id)
        readings = self.readings(cert.batch)
        return {
            "source_accuracy_km": cert.accuracy_km,
            "zero_error_km": readings.zero_error_km,
            "repeatability_km": readings.repeatability_km,
            "temperature_km": abs(bench.temperature_c) * TEMP_COEFF_KM_PER_C,
            "resolution_km": bench.resolution_km,
        }

    # ------------------------------------------------------------ 课堂验收
    def accept_experiment(self, cert_id: str, *, bench_id: str, group: str,
                          instrument_batch: str, spec: ExperimentSpec,
                          true_km: int, as_of: str) -> Acceptance:
        """在本节课堂的同一入口办理验收：合格才落可被前台接纳的记录。

        本条使用**当前**校台条件（温差、分辨率），故换来源或改条件都可见。
        """
        cert = self.certificate(cert_id)
        if bench_id not in self._state["benches"]:
            return self._reject(cert, spec, BENCH_UNKNOWN,
                                f"校台 {bench_id} 未登记")
        bench = self.bench(bench_id)
        if bench.decommissioned_from is not None \
                and bench.decommissioned_from <= as_of:
            return self._reject(cert, spec, BENCH_DECOMMISSIONED,
                                "本节之后校台已停用，不得再做测量")
        if bench.assigned_group is not None and bench.assigned_group != group:
            return self._reject(cert, spec, BENCH_ASSIGNED,
                                f"{bench_id} 已分配给 {bench.assigned_group}")
        if instrument_batch != cert.batch:
            return self._reject(cert, spec, BATCH_MISMATCH,
                                f"仪器批次 {instrument_batch} 不在证 {cert_id}")
        gate = self._coverage_gate(cert, spec)
        if gate:
            return self._reject(cert, spec, *gate)

        terms = self.error_terms(cert, bench_id)
        bound = sum(terms.values())
        measured = _quantize(true_km, bench.resolution_km)
        residual = abs(measured - true_km)
        if bound > spec.required_accuracy_km:
            return self._reject(
                cert, spec, ACCURACY_EXCEEDED,
                f"保守误差上界 {bound:.3f} > 要求 "
                f"{spec.required_accuracy_km:.3f}；各项 {_term_text(terms)}",
                bound=bound, measured=measured)
        if residual > spec.required_accuracy_km:
            return self._reject(
                cert, spec, RESIDUAL_EXCEEDED,
                f"实测残差 {residual:.3f} > 要求 "
                f"{spec.required_accuracy_km:.3f}（分辨率 "
                f"{bench.resolution_km}）", bound=bound, measured=measured)

        record = {
            "cert_id": cert_id, "experiment": spec.name,
            "instrument_batch": instrument_batch, "bench_id": bench_id,
            "group": group, "as_of": as_of,
            "bounds": [spec.start_km, spec.end_km], "measured_km": measured,
            "true_km": true_km, "error_bound_km": bound,
            "required_accuracy_km": spec.required_accuracy_km,
            "error_terms": terms}
        self._state["measurements"].append(record)
        self._save()
        return Acceptance(
            accepted=True, cert_id=cert_id, experiment=spec.name,
            required_accuracy_km=spec.required_accuracy_km,
            bounds=(spec.start_km, spec.end_km), measured_km=measured,
            error_bound_km=bound, residual_km=residual, reason=None,
            detail="合格：保守误差上界与实测残差均在要求内")

    # ------------------------------------------------------------ 开放实验查验
    def verify_experiment(self, cert_id: str, spec: ExperimentSpec,
                          instrument_batch: str) -> Acceptance:
        """本节停用校台后的开放实验只读查验：用冻结进证的签发当刻上界。

        不产生测量记录（校台已停用），只看这张证对实验的量程/精度是否够用。
        """
        cert = self.certificate(cert_id)
        if instrument_batch != cert.batch:
            return self._reject(cert, spec, BATCH_MISMATCH,
                                f"仪器批次 {instrument_batch} 不在证 {cert_id}")
        gate = self._coverage_gate(cert, spec)
        if gate:
            return self._reject(cert, spec, *gate)
        if cert.certified_bound_km > spec.required_accuracy_km:
            return self._reject(
                cert, spec, ACCURACY_EXCEEDED,
                f"证冻结上界 {cert.certified_bound_km:.3f} > 要求 "
                f"{spec.required_accuracy_km:.3f}")
        return Acceptance(
            accepted=True, cert_id=cert_id, experiment=spec.name,
            required_accuracy_km=spec.required_accuracy_km,
            bounds=(spec.start_km, spec.end_km), measured_km=None,
            error_bound_km=cert.certified_bound_km, residual_km=None,
            reason=None, detail="该证的量程与精度满足本开放实验")

    def _coverage_gate(self, cert: InstrumentCalibration, spec: ExperimentSpec
                       ) -> tuple[str, str] | None:
        if cert.kind not in spec.allowed_kinds:
            return (KIND_NOT_ACCEPTED,
                    f"证种类 {cert.kind.value} 不被实验 {spec.name} 接受")
        if spec.requires_fine and cert.kind is not Precision.FINE:
            return (KIND_NOT_ACCEPTED,
                    f"实验 {spec.name} 必须有短段精校等级")
        if spec.needs_beyond_short_span and cert.span_km < spec.length_km:
            return (NOT_COVERED,
                    f"实验需超出短段量程：证跨度 {cert.span_km} < "
                    f"{spec.length_km}")
        if not (cert.start_km <= spec.start_km
                and cert.end_km >= spec.end_km):
            return (NOT_COVERED,
                    f"实验跨度 {spec.start_km}..{spec.end_km} 超出证量程 "
                    f"{cert.start_km}..{cert.end_km}")
        return None

    def _reject(self, cert, spec, reason, detail, bound=0.0, measured=None
                ) -> Acceptance:
        return Acceptance(
            accepted=False, cert_id=cert.cert_id, experiment=spec.name,
            required_accuracy_km=spec.required_accuracy_km,
            bounds=(spec.start_km, spec.end_km), measured_km=measured,
            error_bound_km=bound, residual_km=None, reason=reason,
            detail=detail)

    # ------------------------------------------------------------ 回查旧实验
    def measurements_for_cert(self, cert_id: str) -> list[dict]:
        """旧实验的测量记录按当时那张证找回，不随新条件漂移。"""
        return [m for m in self._state["measurements"]
                if m["cert_id"] == cert_id]

    def measurements(self) -> list[dict]:
        return list(self._state["measurements"])

    def trace_reference(self) -> str:
        """证书来源绑定的可复核指纹（报告、见证段、量程、精度）。"""
        blob = json.dumps(self._state["certs"], sort_keys=True,
                          ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()


def _quantize(value: int, step: float) -> float:
    """按台架可用分辨率量化一次真实长度（步长内四舍五入）。"""
    steps = round(value / step)
    return round(steps * step, 6)


def _term_text(terms: dict) -> str:
    return "、".join(f"{k}={v:.3f}" for k, v in terms.items())


def _load_report(store_dir: str, report_id: str) -> dict:
    with open(os.path.join(store_dir, "reports", f"{report_id}.json"),
              encoding="utf-8") as fh:
        return json.load(fh)
