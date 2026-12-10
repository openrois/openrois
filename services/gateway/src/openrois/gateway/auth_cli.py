"""``openrois-gateway auth``: add identities to an auth file. OpenRoIS extension.

``openrois-gateway auth add lobby-app --see 'reachy-mini/*' --bind 'reachy-mini/*'``
creates a token, prints it once, and appends its hash to the auth file. The token is
not stored anywhere: give it to the application, for example as ``OPENROIS_TOKEN``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml
from openrois.engine.auth import AuthFile, hash_token, new_token


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openrois-gateway auth")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="add a client or an adapter, and print its token")
    add.add_argument("name")
    add.add_argument("--file", type=Path, default=Path("auth.yaml"))
    add.add_argument("--adapter", action="store_true", help="an adapter, not a client")
    add.add_argument("--see", action="append", default=None, help="ref pattern, repeatable")
    add.add_argument("--bind", action="append", default=None, help="ref pattern, repeatable")
    listing = commands.add_parser("list", help="list the identities of an auth file")
    listing.add_argument("--file", type=Path, default=Path("auth.yaml"))
    return parser


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    data = (yaml.safe_load(args.file.read_text()) if args.file.exists() else None) or {}
    if args.command == "list":
        for section in ("clients", "adapters"):
            for item in data.get(section, []):
                allow = item.get("allow", {})
                print(f"{section[:-1]:8} {item["name"]:24} see={allow.get('see', '-')} "
                      f"bind={allow.get('bind', '-')}")
        return 0
    section = "adapters" if args.adapter else "clients"
    if any(e["name"] == args.name for e in data.get(section, [])):
        print(f"{args.name} is already in {args.file}", file=sys.stderr)
        return 2
    token = new_token()
    entry: dict[str, object] = {"name": args.name, "token_sha256": hash_token(token)}
    if not args.adapter:
        entry["allow"] = {"see": args.see or ["*"], "bind": args.bind or []}
    data.setdefault(section, []).append(entry)
    AuthFile.model_validate(data)
    args.file.write_text(yaml.safe_dump(data, sort_keys=False))
    args.file.chmod(0o600)
    print(token)
    print(f"Added {args.name} to {args.file}. The token is shown only once.", file=sys.stderr)
    return 0
