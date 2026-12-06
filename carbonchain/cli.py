"""两个可实际运行的业务入口。

入口一（批外客户递合并请求，收到新报告或按原编号回查延办）::

    python -m carbonchain.cli request --store <工作区> --flight <航班> \\
        --airport <机场账户> --date <出证日> --mode trustee|witness

入口二（按原编号回查；机场拿站级公开视图，审计/受托持授权看明细）::

    python -m carbonchain.cli query --store <工作区> --ref <RQ-/RPT-编号> \\
        --requester <主体> [--detail] [--on-day <日期>]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from .authority import DEFERRED, ISSUED, Certifier, Deferral, Issuance
from .bootstrap import (
    CAL_BATCH,
    CAL_BENCH,
    CAL_FLIGHT,
    build_calculation_demo,
    build_disclosure_demo,
    build_calibration_demo,
    calibration_experiments,
    setup_calibration_lab,
)
from .calibration import (
    BenchLab,
    LabError,
    Precision,
)
from .station import TRUSTEE_MODE, WITNESS_MODE


def _cmd_init(args: argparse.Namespace) -> int:
    if args.demo == "calc":
        ids = build_calculation_demo(args.store)
    elif args.demo == "calibration":
        ids = build_calibration_demo(args.store)
        setup_calibration_lab(args.store)
    else:
        ids = build_disclosure_demo(args.store)
    print(json.dumps({"store": args.store, "demo": args.demo,
                      "piece_ids": ids}, ensure_ascii=False, indent=2))
    return 0


def _cmd_calibrate(args: argparse.Namespace) -> int:
    """申报端 -> 校台：从当日真实见证材料签发一份证。"""
    certifier = Certifier(args.store)
    lab = BenchLab(args.store)
    try:
        source = lab.read_source(
            certifier, flight=args.flight, airport_id=args.airport,
            date=args.date)
        span = None
        if args.span:
            lo, hi = args.span.split(":")
            span = (int(lo), int(hi))
        cert = lab.issue_certificate(
            source, kind=Precision(args.kind), batch_id=args.batch,
            bench_id=args.bench, as_of=args.date, span=span)
    except LabError as exc:
        print(json.dumps({"outcome": "rejected", "reason": exc.reason,
                          "detail": exc.detail}, ensure_ascii=False, indent=2))
        return 2
    payload = {
        "outcome": "issued",
        "source": {
            "report_id": source.report_id,
            "issue_date": source.issue_date,
            "witness_refs": list(source.witness_refs),
            "segments": [list(s) for s in source.segments],
            "envelope": list(source.envelope),
        },
        "certificate": cert.to_dict(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_accept(args: argparse.Namespace) -> int:
    """校台：在本班同一入口办理课堂验收，合格才落测量记录。"""
    lab = BenchLab(args.store)
    spec = calibration_experiments()[args.experiment]
    try:
        result = lab.accept_experiment(
            args.cert, bench_id=args.bench, group=args.group,
            instrument_batch=args.batch, spec=spec, true_km=args.true_km,
            as_of=args.date)
    except (LabError, KeyError) as exc:
        print(json.dumps({"accepted": False,
                          "reason": getattr(exc, "reason", "unknown"),
                          "detail": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.accepted else 2


def _cmd_verify(args: argparse.Namespace) -> int:
    """场内：下节开放实验对已签发的证做只读查验（校台已停用）。"""
    lab = BenchLab(args.store)
    spec = calibration_experiments()[args.experiment]
    result = lab.verify_experiment(args.cert, spec, args.batch)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.accepted else 2


def _cmd_measurements(args: argparse.Namespace) -> int:
    """场内：旧实验的测量记录按当时那张证找回。"""
    lab = BenchLab(args.store)
    records = lab.measurements_for_cert(args.cert)
    print(json.dumps({"cert_id": args.cert, "records": records,
                      "trace_reference": lab.trace_reference()},
                     ensure_ascii=False, indent=2))
    return 0


def _cmd_request(args: argparse.Namespace) -> int:
    certifier = Certifier(args.store)
    witnesses = (certifier.registry.witnesses_for(args.flight, args.date)
                 if args.mode == WITNESS_MODE else None)
    outcome = certifier.submit_merge(
        flight=args.flight, airport_id=args.airport,
        request_date=args.date, mode=args.mode, witnesses=witnesses)
    if isinstance(outcome, Deferral):
        payload = {"outcome": DEFERRED, **asdict(outcome)}
    else:
        assert isinstance(outcome, Issuance)
        payload = {"outcome": ISSUED, "report": asdict(outcome)}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["outcome"] == ISSUED else 2


def _cmd_query(args: argparse.Namespace) -> int:
    certifier = Certifier(args.store)
    try:
        result = certifier.query(
            args.ref, requester=args.requester,
            detail=args.detail, on_day=args.on_day)
    except KeyError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="carbonchain",
        description="虚构交通链碳排里程归集与出证（两个业务入口）")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="从零造一个演示工作区（固定小区块源）")
    init.add_argument("--store", required=True, help="工作区目录")
    init.add_argument("--demo", required=True,
                      choices=["calc", "disclosure", "calibration"])
    init.set_defaults(func=_cmd_init)

    cal = sub.add_parser("calibrate", help="申报端→校台：从当日见证材料签定证书")
    cal.add_argument("--store", required=True)
    cal.add_argument("--flight", default=CAL_FLIGHT)
    cal.add_argument("--airport", default="HGH")
    cal.add_argument("--date", required=True)
    cal.add_argument("--kind", required=True,
                     choices=[Precision.FINE.value, Precision.WIDE.value])
    cal.add_argument("--batch", default=CAL_BATCH)
    cal.add_argument("--bench", default=CAL_BENCH)
    cal.add_argument("--span", default=None,
                     help="可选量程 lo:hi（精校必须落在单段连续见证内）")
    cal.set_defaults(func=_cmd_calibrate)

    acc = sub.add_parser("accept", help="校台：本班课堂验收（合格才落记录）")
    acc.add_argument("--store", required=True)
    acc.add_argument("--cert", required=True)
    acc.add_argument("--bench", default=CAL_BENCH)
    acc.add_argument("--batch", default=CAL_BATCH)
    acc.add_argument("--group", default="GROUP-1")
    acc.add_argument("--experiment", required=True,
                     choices=["class_short_mid"])
    acc.add_argument("--true-km", type=int, default=10)
    acc.add_argument("--date", default="2026-10-05")
    acc.set_defaults(func=_cmd_accept)

    ver = sub.add_parser("verify", help="场内：下节开放实验对证书只读查验")
    ver.add_argument("--store", required=True)
    ver.add_argument("--cert", required=True)
    ver.add_argument("--batch", default=CAL_BATCH)
    ver.add_argument("--experiment", required=True,
                     choices=["open_wide_span", "open_fine_short"])
    ver.set_defaults(func=_cmd_verify)

    meas = sub.add_parser("measurements", help="场内：按证书编号找回旧实验记录")
    meas.add_argument("--store", required=True)
    meas.add_argument("--cert", required=True)
    meas.set_defaults(func=_cmd_measurements)

    req = sub.add_parser("request", help="入口一：递交合并请求")
    req.add_argument("--store", required=True, help="工作区目录")
    req.add_argument("--flight", required=True)
    req.add_argument("--airport", required=True)
    req.add_argument("--date", required=True, help="出证日 YYYY-MM-DD")
    req.add_argument("--mode", required=True,
                     choices=[TRUSTEE_MODE, WITNESS_MODE])
    req.set_defaults(func=_cmd_request)

    qry = sub.add_parser("query", help="入口二：按原编号回查")
    qry.add_argument("--store", required=True, help="工作区目录")
    qry.add_argument("--ref", required=True, help="RQ-xxxx 或 RPT-xxxx-xxx")
    qry.add_argument("--requester", required=True,
                     help="查询主体（机场账户/审计人/受托席/承运商）")
    qry.add_argument("--detail", action="store_true",
                     help="请求分段来历（按查询日重新验权）")
    qry.add_argument("--on-day", default=None,
                     help="验权日期 YYYY-MM-DD，默认系统当天")
    qry.set_defaults(func=_cmd_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
