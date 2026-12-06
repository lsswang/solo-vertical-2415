"""刻度台验收：宽量程 vs 精校、来源跨度、保守误差、停用后开放实验与回查。"""

from __future__ import annotations

import os
import tempfile
import unittest

from carbonchain.authority import Certifier
from carbonchain.bootstrap import (
    AIRPORT,
    CAL_BATCH,
    CAL_BENCH,
    CAL_FLIGHT,
    D_CLASS,
    D_NEXT,
    build_calibration_demo,
    calibration_experiments,
    set_calibration_source,
    setup_calibration_lab,
)
from carbonchain.calibration import (
    ACCURACY_EXCEEDED,
    BATCH_MISMATCH,
    BENCH_DECOMMISSIONED,
    FINE_SPAN_GAPPED,
    KIND_NOT_ACCEPTED,
    NOT_COVERED,
    BenchLab,
    LabError,
    Precision,
    SourceCertificate,
)


class CalibrationScenarios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "cal")
        build_calibration_demo(self.dir)
        self.lab = setup_calibration_lab(self.dir)
        self.certifier = Certifier(self.dir)
        self.specs = calibration_experiments()

    def tearDown(self):
        self.tmp.cleanup()

    def _source(self, date: str = D_CLASS):
        return self.lab.read_source(
            self.certifier, flight=CAL_FLIGHT, airport_id=AIRPORT, date=date)

    def _issue(self, kind: Precision, date: str = D_CLASS, source=None,
               span=None):
        self.issued_source = source or self._source(date)
        return self.lab.issue_certificate(
            self.issued_source, kind=kind, batch_id=CAL_BATCH,
            bench_id=CAL_BENCH, as_of=date, span=span)

    def _accept(self, cert_id, spec, true_km=10, group="GROUP-1",
                batch=CAL_BATCH, date=D_CLASS):
        return self.lab.accept_experiment(
            cert_id, bench_id=CAL_BENCH, group=group,
            instrument_batch=batch, spec=spec, true_km=true_km, as_of=date)

    # ------------------------------------------------------------ 来源读取
    def test_source_reads_real_witness_segments_from_day_issuance(self):
        source = self._source()
        # 来源必须来自当日真实签出的见证报告，而不是假定整段
        self.assertEqual(source.segments, ((0, 50), (60, 100)))

    # ------------------------------------------------------------ 宽量程 vs 精校
    def test_wide_range_spans_envelope_across_gap(self):
        cert = self._issue(Precision.WIDE)
        self.assertEqual((cert.start_km, cert.end_km), (0, 100))
        self.assertEqual(cert.kind, Precision.WIDE)
        # 绑定的是签发当刻读到的来源报告，而不是事后重读的那一份
        self.assertEqual(cert.source_report_id, self.issued_source.report_id)
        # 宽量程数据保留实际见证段，便于复核空隙
        self.assertEqual(cert.source_segments, ((0, 50), (60, 100)))

    def test_precision_never_stitches_across_unwitnessed_gap(self):
        cert = self._issue(Precision.FINE)
        self.assertLessEqual(cert.span_km, 50)          # 只落最长连续段
        self.assertTrue(any(s <= cert.start_km and cert.end_km <= e
                            for s, e in cert.source_segments))
        # 显式要求跨空隙的精校跨度必须被拒绝（分段无见证不能拼成精校）
        gap_span = (0, 100)
        combined = SourceCertificate(
            report_id="X", issue_date=D_CLASS, witness_refs=("W",),
            segments=((0, 50), (60, 100)))
        with self.assertRaises(LabError) as ctx:
            self.lab.issue_certificate(
                combined, kind=Precision.FINE, batch_id=CAL_BATCH,
                bench_id=CAL_BENCH, as_of=D_CLASS, span=gap_span)
        self.assertEqual(ctx.exception.reason, FINE_SPAN_GAPPED)

    # ------------------------------------------------------------ 一次正常标定
    def test_normal_calibration_yields_front_desk_accepted_record(self):
        cert = self._issue(Precision.WIDE)
        result = self._accept(cert.cert_id, self.specs["class_short_mid"])
        self.assertTrue(result.accepted)
        self.assertEqual(result.cert_id, cert.cert_id)
        record = self.lab.measurements_for_cert(cert.cert_id)
        self.assertEqual(len(record), 1)
        # 记录钉住当时的证书编号与量程，可被前台接纳
        self.assertEqual(record[0]["cert_id"], cert.cert_id)
        self.assertEqual(record[0]["bounds"], [20, 30])

    def test_both_kinds_serve_the_class_experiment(self):
        wide = self._issue(Precision.WIDE)
        fine = self._issue(Precision.FINE)
        self.assertTrue(self._accept(
            wide.cert_id, self.specs["class_short_mid"]).accepted)
        self.assertTrue(self._accept(
            fine.cert_id, self.specs["class_short_mid"]).accepted)

    # ------------------------------------------------------------ 换来源的可见后果
    def test_narrower_source_same_bench_changes_observable_outcome(self):
        wide = self._issue(Precision.WIDE)
        self.assertTrue(self._accept(
            wide.cert_id, self.specs["class_short_mid"]).accepted)

        # 保持校台不变，换成合法但覆盖更窄的来源（仍双方见证、坐标已核准）
        set_calibration_source(self.dir, (0, 25), (60, 90))
        self.certifier = Certifier(self.dir)
        narrow = self._issue(Precision.WIDE)
        self.assertEqual((narrow.start_km, narrow.end_km), (0, 90))
        # 同一入口：宽量程证已不足以让下节"超出短段量程"实验合格
        self.assertFalse(self.lab.verify_experiment(
            narrow.cert_id, self.specs["open_wide_span"], CAL_BATCH).accepted)
        # 精校跨度随之缩短，短段精校实验也被迫缩到更短一段
        fine = self._issue(Precision.FINE)
        self.assertLessEqual(fine.span_km, 30)

        # 复原来源，同一入口重新合格
        set_calibration_source(self.dir, (0, 50), (60, 100))
        self.certifier = Certifier(self.dir)
        restored = self._issue(Precision.WIDE)
        self.assertTrue(self.lab.verify_experiment(
            restored.cert_id, self.specs["open_wide_span"], CAL_BATCH).accepted)

    # ------------------------------------------------------------ 场内条件变化
    def test_temperature_alone_can_flip_class_acceptance(self):
        wide = self._issue(Precision.WIDE)
        ok = self._accept(wide.cert_id, self.specs["class_short_mid"])
        self.assertTrue(ok.accepted)
        # 只让场内温差变化，同一入口重新办
        self.lab.update_bench(CAL_BENCH, temperature_c=6.0)
        hot = self._accept(wide.cert_id, self.specs["class_short_mid"])
        self.assertFalse(hot.accepted)
        self.assertEqual(hot.reason, ACCURACY_EXCEEDED)
        self.assertAlmostEqual(hot.error_bound_km, 0.51, places=6)

    def test_resolution_drop_alone_can_flip_class_acceptance(self):
        wide = self._issue(Precision.WIDE)
        self.assertTrue(self._accept(
            wide.cert_id, self.specs["class_short_mid"]).accepted)
        # 只让校台可用分辨率下降，同一入口重新办
        self.lab.update_bench(CAL_BENCH, resolution_km=0.20)
        coarse = self._accept(wide.cert_id, self.specs["class_short_mid"])
        self.assertFalse(coarse.accepted)
        self.assertEqual(coarse.reason, ACCURACY_EXCEEDED)
        self.assertAlmostEqual(coarse.error_bound_km, 0.57, places=6)

    # ------------------------------------------------------------ 停用后开放实验
    def test_cert_supports_class_and_one_next_experiment_each(self):
        wide = self._issue(Precision.WIDE)
        fine = self._issue(Precision.FINE)
        # 两张证都是在停用日前于本节签发，联合覆盖两个开放的实验
        self.assertTrue(self.lab.verify_experiment(
            wide.cert_id, self.specs["open_wide_span"], CAL_BATCH).accepted)
        self.assertTrue(self.lab.verify_experiment(
            fine.cert_id, self.specs["open_fine_short"], CAL_BATCH).accepted)

    def test_open_experiments_reject_the_wrong_kind(self):
        wide = self._issue(Precision.WIDE)
        fine = self._issue(Precision.FINE)
        wrong_wide = self.lab.verify_experiment(
            wide.cert_id, self.specs["open_fine_short"], CAL_BATCH)
        self.assertFalse(wrong_wide.accepted)
        self.assertEqual(wrong_wide.reason, KIND_NOT_ACCEPTED)
        wrong_fine = self.lab.verify_experiment(
            fine.cert_id, self.specs["open_wide_span"], CAL_BATCH)
        self.assertFalse(wrong_fine.accepted)
        self.assertEqual(wrong_fine.reason, KIND_NOT_ACCEPTED)

    def test_bench_decommissioned_blocks_second_calibration_after_class(self):
        self._issue(Precision.WIDE, date=D_CLASS)
        with self.assertRaises(LabError) as ctx:
            self.lab.issue_certificate(
                self._source(D_NEXT), kind=Precision.FINE,
                batch_id=CAL_BATCH, bench_id=CAL_BENCH, as_of=D_NEXT)
        self.assertEqual(ctx.exception.reason, BENCH_DECOMMISSIONED)
        # 停用后也不得在同一台架办理新的课堂测量
        cert = self.lab.certificates_active_on(D_CLASS)[0]
        blocked = self._accept(cert.cert_id, self.specs["class_short_mid"],
                               date=D_NEXT)
        self.assertFalse(blocked.accepted)
        self.assertEqual(blocked.reason, BENCH_DECOMMISSIONED)

    def test_cert_range_cannot_serve_wide_experiment(self):
        # 只签精校窄证时，超出短段量程的实验应在量程上被拒，而不是靠种类
        fine = self._issue(Precision.FINE)
        narrow_spec = self.specs["open_wide_span"]
        result = self.lab.verify_experiment(fine.cert_id, narrow_spec,
                                            CAL_BATCH)
        self.assertFalse(result.accepted)
        self.assertIn(result.reason, (NOT_COVERED, KIND_NOT_ACCEPTED))

    # ------------------------------------------------------------ 仪器批次门控
    def test_acceptance_rejects_instrument_batch_mismatch(self):
        wide = self._issue(Precision.WIDE)
        result = self._accept(wide.cert_id, self.specs["class_short_mid"],
                              batch="BATCH-999")
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, BATCH_MISMATCH)

    # ------------------------------------------------------------ 回查旧实验
    def test_old_measurement_still_found_by_its_certificate(self):
        old_cert = self._issue(Precision.WIDE)
        self._accept(old_cert.cert_id, self.specs["class_short_mid"])
        # 换来源、改条件、再签新版之后，旧记录仍按旧证编号找回
        set_calibration_source(self.dir, (0, 50), (60, 100))
        self.certifier = Certifier(self.dir)
        self.lab.update_bench(CAL_BENCH, temperature_c=6.0)
        new_cert = self._issue(Precision.WIDE)
        self.assertNotEqual(new_cert.cert_id, old_cert.cert_id)
        self.assertEqual(new_cert.supersedes_cert, old_cert.cert_id)
        old_records = self.lab.measurements_for_cert(old_cert.cert_id)
        self.assertEqual(len(old_records), 1)
        self.assertEqual(old_records[0]["bounds"], [20, 30])
        # 新证尚未产生记录，两者互不串读
        self.assertEqual(self.lab.measurements_for_cert(new_cert.cert_id), [])

    # ------------------------------------------------------------ 只分配给一组
    def test_bench_assigned_to_exactly_one_group(self):
        self.lab.assign_bench(CAL_BENCH, "GROUP-1")
        wide = self._issue(Precision.WIDE)
        # 另一组在同一台架办理被拒
        other = self._accept(wide.cert_id, self.specs["class_short_mid"],
                             group="GROUP-2")
        self.assertFalse(other.accepted)
        self.assertTrue(other.reason)
        # 原组照常合格
        self.assertTrue(self._accept(
            wide.cert_id, self.specs["class_short_mid"], group="GROUP-1"
        ).accepted)


if __name__ == "__main__":
    unittest.main(verbosity=2)
