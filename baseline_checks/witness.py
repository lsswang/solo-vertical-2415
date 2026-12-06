"""An airport can consume a normal approved interval-witness report."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carbonchain import Certifier
from carbonchain.bootstrap import AIRPORT, D_AFTER_REVOKE, FLIGHT, build_disclosure_demo
from carbonchain.station import WITNESS_MODE


def run():
    with TemporaryDirectory() as scratch:
        build_disclosure_demo(scratch)
        certifier = Certifier(scratch)
        issued = certifier.submit_merge(flight=FLIGHT, airport_id=AIRPORT,
                                        request_date=D_AFTER_REVOKE, mode=WITNESS_MODE)
        report = Certifier(scratch).query(issued.report_id, requester=AIRPORT)
        assert issued.net_km == 100 and issued.station_detail["segments"]
        assert all(segment["source_kind"] == "witness" for segment in issued.station_detail["segments"])
        assert report["view"] == "station-level-public" and report["public"]["net_km"] == 100
        assert "station_detail" not in report
        print("共认坐标生效后正常签出 100 公里；机场读取站级凭证且不会收到片级明细。")


if __name__ == "__main__":
    run()
