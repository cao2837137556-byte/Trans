"""Retain failed attempts; accept using the fixed real-wire and scoring criteria."""
import sys
import traceback
from batch_io import pilot_captures
from evaluate_v2 import precheck
from protocol_v2 import RUN,save


def run(attempt):
    try:
        paths=pilot_captures(attempt)
        save(RUN/("PILOT_CAPTURE_"+attempt+".json"),dict(status="PASS",paths=[p.relative_to(RUN).as_posix() for p in paths]))
        report=precheck(attempt)
        assert report["status"]=="PASS", ("PILOT_BALANCE",report["failed"])
    except Exception as exc:
        save(RUN/("PILOT_FAILURE_"+attempt+".json"),dict(status="FAIL",error=repr(exc),traceback=traceback.format_exc()))
        raise


if __name__=="__main__":
    run(sys.argv[1])

