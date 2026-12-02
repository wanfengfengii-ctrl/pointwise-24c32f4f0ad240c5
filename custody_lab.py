import argparse
import base64
import json
import struct
from tempfile import TemporaryDirectory
from unittest.mock import patch

from air.stream import PortUnavailable
from material.library import MaterialLibrary
from tests.test_broadcast import BEAT_NS, Radio, encoded, pcm


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def expect_status(error, status):
    expect(getattr(error.__cause__, "code", None), status)


def interrupt(relay, action, before_request):
    original = relay.forward
    hits = []

    def forward(path, data):
        if path == action and before_request:
            hits.append(path)
            return False, None
        reply, result = original(path, data)
        if path == action and reply and not hits:
            hits.append(path)
            return False, None
        return reply, result

    relay.forward = forward
    return hits


def check_unsent(radio, identity, frame):
    try:
        result = radio.air.post("frame_receipt", {**identity, "frame": frame})
    except ValueError as error:
        expect_status(error, 404)
    else:
        raise AssertionError(f"unsent frame returned a receipt: {result!r}")


def exercise(radio, args):
    identity = {"session": "sample"}
    values = [0, 22, 33, 44] if args.mixed else [11, 22, 33, 44]
    revision = radio.add("voice", values)["revision"]
    rundown = [{"clip": "voice", "revision": revision, "offset": 0, "count": len(values)}]
    kinds = ["original"] * len(values)
    samples = values.copy()
    if args.mixed:
        rundown.append({"empty": 1})
        kinds[1] = "redacted"
        kinds.append("empty")
        samples[1] = 0
        samples.append(0)
    settings = {**identity, "rundown": rundown}
    if not args.legacy:
        settings["hot_frames"] = 3
    opened = radio.desk.post("session_open", settings)
    count = len(kinds)
    expect(opened["frame_count"], count)
    radio.now = opened["opened_ns"] + count * BEAT_NS
    if args.mixed:
        expect(radio.redact(2, 2, session=identity["session"])["state"], "confirmed")

    firsts = []
    action = (args.drop_action or args.block_action or "").lstrip("/")
    for frame, kind, sample in zip(range(1, count + 1), kinds, samples):
        if frame == count:
            check_unsent(radio, identity, frame)
            expect(radio.desk.post("session_close", identity)["state"], "incomplete")
        inject = bool(action) and frame == args.fault_frame
        if inject:
            hits = interrupt(radio.to_desk, action, args.block_action is not None)
            try:
                first = radio.send(frame, session=identity["session"])
            except PortUnavailable as error:
                expect_status(error, 503)
                check_unsent(radio, identity, frame)
                expect(radio.desk.post("session_close", identity)["state"], "incomplete")
                first = None
            if not hits:
                raise AssertionError(f"no traffic intercepted for {action}")
            radio.restart()
            receipt = radio.send(frame, session=identity["session"])
            if first is not None:
                expect(receipt, first)
        else:
            receipt = radio.send(frame, session=identity["session"])
        expect(receipt, {**identity, "frame": frame, "operation": f"send-{frame}",
                         "kind": kind, "source": opened["beats"][frame - 1]["source"],
                         "audio_b64": encoded(pcm([sample]))})
        firsts.append(receipt)

    radio.restart()
    with patch.object(MaterialLibrary, "read_frame", side_effect=ValueError("source_unavailable")):
        expect(radio.history(identity["session"]), firsts)
        for receipt in firsts:
            frame = receipt["frame"]
            expect(radio.air.post("frame_receipt", {**identity, "frame": frame}), receipt)
            expect(radio.send(frame, session=identity["session"]), receipt)
        late = radio.redact(1, count, operation="after-playout", session=identity["session"])
        expect(late["frames"], [
            {"frame": frame, "classification": "sent_original" if kind == "original" else "sent_silence"}
            for frame, kind in enumerate(kinds, 1)
        ])
        report = radio.desk.post("session_close", identity)
    expect(report["state"], "closed")
    expect(report["coverage"], {"planned": count, "delivered": count, "missing": []})
    expect([(row["frame"], row["actual_kind"], row["send_operation"], row["source"]) for row in report["rows"]],
           [(r["frame"], r["kind"], r["operation"], r["source"]) for r in firsts])
    radio.restart()
    expect(radio.desk.post("review_get", {"report_id": report["report_id"]}), report)
    print(json.dumps({"receipts": [
        {"frame": r["frame"], "operation": r["operation"], "kind": r["kind"],
         "first_sample": struct.unpack_from("<h", base64.b64decode(r["audio_b64"]))[0]}
        for r in firsts
    ], "report": report}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="柳桥社区电台四帧播出和原执回读演练")
    parser.add_argument("--legacy", action="store_true", help="按普通场开场")
    parser.add_argument("--mixed", action="store_true", help="加入全零原声、替代静音和空拍")
    failure = parser.add_mutually_exclusive_group()
    failure.add_argument("--drop-action", help="丢掉指定控制台路径的一次成功回包")
    failure.add_argument("--block-action", help="扣住发往指定控制台路径的请求，直到重开")
    parser.add_argument("--fault-frame", type=int, default=4, help="从这一拍的送播开始注入故障")
    args = parser.parse_args()
    if not 1 <= args.fault_frame <= (5 if args.mixed else 4):
        parser.error("故障时机须是节目中的一拍")
    with TemporaryDirectory(prefix="liuqiao-custody-") as directory:
        radio = Radio(directory)
        radio.start()
        try:
            exercise(radio, args)
        finally:
            radio.stop()


if __name__ == "__main__":
    main()
