#!/usr/bin/env python3
"""List the TCP sockets a process owns and flag any non-loopback peer.

Used by the RC offline verification to show that the running package only speaks loopback.
Reads ``/proc/<pid>/fd`` for socket inodes and matches them against ``/proc/net/tcp`` +
``/proc/net/tcp6`` (the network namespace of the host). No privileges required.

    python3 socket_audit.py --pid 1234 --json sockets.json
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

LOOPBACK_V4 = {"0100007F", "00000000"}  # 127.0.0.1, wildcard (listener)
LOOPBACK_V6 = {"00000000000000000000000000000000", "00000000000000000000000001000000"}


def decode_v4(hex_address: str) -> str:
    raw = bytes.fromhex(hex_address)
    return ".".join(str(part) for part in raw[::-1])


def decode_v6(hex_address: str) -> str:
    raw = bytes.fromhex(hex_address)
    groups = [raw[index : index + 4][::-1].hex() for index in range(0, 16, 4)]
    text = ":".join(groups)
    if text == "0000:0000:0000:0000:0000:0000:0000:0000":
        return "::"
    if text == "0000:0000:0000:0000:0000:0000:0000:0001":
        return "::1"
    return text


def loopback(address: str, ip: str) -> bool:
    if ip in {"127.0.0.1", "0.0.0.0", "::", "::1"}:
        return True
    if ip.startswith("127."):
        return True
    if ip.startswith("0000:0000:0000:0000:0000:ffff:7f") or ip.startswith("::ffff:127."):
        return True
    return False


STATES = {
    "01": "ESTABLISHED",
    "02": "SYN_SENT",
    "03": "SYN_RECV",
    "04": "FIN_WAIT1",
    "05": "FIN_WAIT2",
    "06": "TIME_WAIT",
    "07": "CLOSE",
    "08": "CLOSE_WAIT",
    "09": "LAST_ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
}


def sockets_for_pid(pid: int) -> list[dict[str, str]]:
    inodes: set[str] = set()
    fd_dir = Path(f"/proc/{pid}/fd")
    for entry in fd_dir.iterdir():
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target.startswith("socket:["):
            inodes.add(target[len("socket:[") : -1])

    rows: list[dict[str, str]] = []
    for table, family in (("/proc/net/tcp", "tcp4"), ("/proc/net/tcp6", "tcp6")):
        path = Path(table)
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()[1:]
        for line in lines:
            fields = line.split()
            if len(fields) < 10:
                continue
            local, remote, state, inode = fields[1], fields[2], fields[3], fields[9]
            if inode not in inodes:
                continue
            local_address, local_port = local.split(":")
            remote_address, remote_port = remote.split(":")
            row = {
                "family": family,
                "state": STATES.get(state, state),
                "local": f"{decode_v4(local_address) if family == 'tcp4' else decode_v6(local_address)}:{int(local_port, 16)}",
                "remote": f"{decode_v4(remote_address) if family == 'tcp4' else decode_v6(remote_address)}:{int(remote_port, 16)}",
            }
            row["loopback"] = str(loopback(remote_address, row["remote"].rsplit(":", 1)[0])).lower()
            rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit one process's TCP sockets")
    parser.add_argument("--pid", type=int, default=0)
    parser.add_argument("--json", default="")
    parser.add_argument(
        "--sum-json",
        default="",
        help="directory of sockets-*.json files: print the total non-loopback peer count",
    )
    parser.add_argument(
        "--watch-seconds",
        type=float,
        default=0.0,
        help="sample repeatedly for this long (used while the traffic runs) and report the maximum",
    )
    parser.add_argument("--interval", type=float, default=0.2)
    args = parser.parse_args(argv)

    if args.sum_json:
        import glob

        total = 0
        for path in sorted(glob.glob(f"{args.sum_json}/sockets-*.json")):
            with open(path, encoding="utf-8") as handle:
                total += len(json.load(handle).get("non_loopback_peers", []))
        print(total)
        return 0 if total == 0 else 1

    if not args.pid:
        parser.error("--pid is required unless --sum-json is used")

    if args.watch_seconds > 0:
        import time

        deadline = time.monotonic() + args.watch_seconds
        samples = 0
        max_sockets = 0
        seen_external: list[dict[str, str]] = []
        last_report = 0.0

        def report(final: bool) -> None:
            line = f"samples={samples} max_sockets={max_sockets} non_loopback_peers={len(seen_external)}"
            print(line, flush=True)
            if args.json:
                Path(args.json).write_text(
                    json.dumps(
                        {
                            "pid": args.pid,
                            "watch_seconds": args.watch_seconds,
                            "samples": samples,
                            "max_sockets": max_sockets,
                            "non_loopback_peers": seen_external,
                            "final": final,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )

        while time.monotonic() < deadline:
            rows = sockets_for_pid(args.pid)
            samples += 1
            max_sockets = max(max_sockets, len(rows))
            for row in rows:
                if (
                    row["loopback"] != "true"
                    and row["state"] not in {"LISTEN", "CLOSE", "TIME_WAIT"}
                    and row not in seen_external
                ):
                    seen_external.append(row)
            now = time.monotonic()
            if now - last_report >= 2.0:
                last_report = now
                report(False)
            time.sleep(args.interval)
        report(True)
        for row in seen_external[:10]:
            print(f"  {row['state']:12} {row['local']} -> {row['remote']}")
        return 1 if seen_external else 0

    rows = sockets_for_pid(args.pid)
    external = [
        row
        for row in rows
        if row["loopback"] != "true" and row["state"] not in {"LISTEN", "CLOSE"}
    ]
    for row in rows:
        print(f"{row['family']:5} {row['state']:12} {row['local']:22} -> {row['remote']:22} loopback={row['loopback']}")
    print(f"\nsockets={len(rows)} non_loopback_peers={len(external)}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"pid": args.pid, "sockets": rows, "non_loopback_peers": external}, indent=2),
            encoding="utf-8",
        )
    return 1 if external else 0


if __name__ == "__main__":
    raise SystemExit(main())
