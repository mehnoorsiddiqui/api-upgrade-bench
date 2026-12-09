"""Turn one Moov spec snapshot into the generator input the bench uses.

Every rule changes the generator input, never the API on the wire, and all of them run on every
snapshot, so none of them can appear as a change between two steps. In order:

1. API version header. Moov selects the API version with the `X-Moov-Version` header. Its spec
   declares it as an optional parameter (`components.parameters.VersionHeader`, a one-value enum
   marked `x-speakeasy-ignore`) on every operation; Moov's own SDK ignores the parameter and sends the
   version itself. A Codegen v4 SDK would leave it unset unless every caller passed it, and Moov
   answers a request without it as v2024.01. So the enum is dropped and the snapshot's version
   becomes the parameter's `default`: Codegen v4 initialises the request property to it
   (`XMoovVersion = "v2026.10.00"`), so each SDK version asks for the API version it was built from
   and a caller can still override it. (`x-additional-headers` on the security scheme, as apis/square
   uses for `Square-Version`, is ignored by Codegen v4: that SDK sends no version header.)
2. Shared parameters are inlined: every `$ref` to `components.parameters` is replaced by a copy of
   the parameter and `components.parameters` is dropped. The SDK is the same either way, and a
   change to a shared parameter then shows up on each operation that uses it, where the bench's
   change types are defined.
3. info.version is set by the caller (the bench version).

Usage: python normalize.py SNAPSHOT OUT --version X.Y.Z [--report R.json]
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

import yaml

VERSION_PARAM = "VersionHeader"
HEADER = "X-Moov-Version"
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def default_version_header(spec: dict, report: dict) -> None:
    header = spec.get("components", {}).get("parameters", {}).get(VERSION_PARAM)
    if header is None or header.get("name") != HEADER or header.get("in") != "header":
        raise ValueError(f"expected components.parameters.{VERSION_PARAM} to declare the {HEADER} header")
    schema = header["schema"]
    enum = schema.pop("enum", [])
    if len(enum) != 1:
        raise ValueError(f"{HEADER} enum has {len(enum)} values, expected one")
    schema["default"] = enum[0]
    report["api_version"] = enum[0]


def inline_parameters(spec: dict, report: dict) -> None:
    params = spec.get("components", {}).pop("parameters", {})
    prefix = "#/components/parameters/"
    count = 0
    for item in spec["paths"].values():
        for key, op in item.items():
            if key not in METHODS and key != "parameters":
                continue
            plist = op if key == "parameters" else op.get("parameters", [])
            for i, p in enumerate(plist):
                ref = p.get("$ref")
                if isinstance(ref, str) and ref.startswith(prefix):
                    plist[i] = copy.deepcopy(params[ref[len(prefix):]])
                    count += 1
    leftover = json.dumps(spec).count(f'"{prefix}')
    if leftover:
        raise ValueError(f"{leftover} references to {prefix} outside operation parameter lists")
    report["parameters_inlined"] = count


def normalize(snapshot: dict, version: str) -> tuple[dict, dict]:
    spec = copy.deepcopy(snapshot)
    report: dict = {}
    default_version_header(spec, report)
    inline_parameters(spec, report)
    spec["info"]["version"] = version
    return spec, report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("snapshot")
    ap.add_argument("out")
    ap.add_argument("--version", required=True)
    ap.add_argument("--report")
    args = ap.parse_args()
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    snapshot = yaml.load(Path(args.snapshot).read_text(encoding="utf-8"), Loader=loader)
    spec, report = normalize(snapshot, args.version)
    Path(args.out).write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
