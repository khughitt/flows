"""Drive an attended Band dispatch through the source recorder and journal acknowledgement."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile

from flows.commands import record
from flows.review import band, dispatch
from flows.review.contracts import encode

__all__ = ["run", "resume"]


def run(task, path, checkout):
    slot = dispatch.open_slot(task, path, checkout, required_selector="band")
    return resume(task, slot["key"], checkout, submit=True)


def resume(task, key, checkout, *, submit=False, cancel=False):
    slot, receipt, settled = dispatch.band_state(task, key)
    if slot is None or slot["request"]["selector"] != "band":
        raise dispatch.DispatchError("no bound Band dispatch for this occurrence")
    if settled:
        return receipt
    dispatch.require_band_host(task, slot)
    key = slot["key"]
    row = band.cancel(slot, checkout) if cancel else band.call(checkout, "inspect", key)
    band.require_namespace(slot, row)
    if row.get("status") == "absent":
        if receipt is not None:
            raise dispatch.DispatchError("source has a result but the Band journal has no attempt")
        if not submit:
            return {"key": key, "outcome": "awaiting admission"}
        dispatch.require_admission(task, slot, checkout)
        row = band.submit(slot, checkout)
    if row.get("status") == "cancelled-before-admission":
        return dispatch.settle_band(slot, row)
    band.admission(slot, row)
    if row.get("stop") and row.get("executionHeld") and not cancel:
        row = band.cancel(slot, checkout)
    if receipt is None and row.get("status") == "sealed":
        raw, evidence = band.handoff(slot, row, require_permit=False)
        band.call(checkout, "permit", key, evidence["attempt"], sha256(raw).hexdigest())
        row = band.call(checkout, "inspect", key)
    if receipt is None and row.get("permit") is not None:
        raw, evidence = band.handoff(slot, row)
        with tempfile.TemporaryDirectory(prefix="flows-band-record-") as directory:
            path = Path(directory) / "sealed-review.json"
            path.write_bytes(raw)
            try:
                record.record(task, path, evidence["session"], checkout, key, quiet=True)
            except record.RejectedReview as error:
                receipt = dispatch.refuse_band(slot, row, str(error))
        if receipt is None:
            _, receipt, _ = dispatch.band_state(task, key)
        if receipt is None:
            raise dispatch.DispatchError("the recorder returned without a durable dispatch result")
    if receipt is not None and receipt["outcome"] != "stopped":
        acknowledgement = {"permit": receipt["permit"],
                           "publication": {"outcome": receipt["outcome"],
                                           "receiptDigest": sha256(encode(receipt)).hexdigest()}}
        with tempfile.TemporaryDirectory(prefix="flows-band-ack-") as directory:
            path = Path(directory) / "source-result.json"
            path.write_text(json.dumps(acknowledgement))
            row = band.call(checkout, "ack", key, path)
    if row.get("status") == "stopped" or receipt is not None:
        result = dispatch.settle_band(slot, row)
        if result is not None:
            return result
    return {"key": key, "attempt": row["attempt"], "outcome": row["status"]}
