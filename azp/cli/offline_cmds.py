"""Offline Windows CLI exploration utilities; no game/window I/O."""
from __future__ import annotations

import argparse

from .common import _out


def cmd_map_register(args: argparse.Namespace) -> None:
    from azp.map_register import register

    _out(register(args.source, args.target, tuple(args.point),
                  source_crop=args.source_crop, target_crop=args.target_crop), indent=None)


def cmd_wumi_receipt(args: argparse.Namespace) -> None:
    from azp.wumi import receipt

    _out(receipt(site=args.site, observation=args.observation,
                 before_region=args.before_region, after_region=args.after_region,
                 before_count=args.before_count, after_count=args.after_count,
                 before_frame=args.before_frame, after_frame=args.after_frame), indent=None)


def register_parsers(sub: argparse._SubParsersAction) -> None:
    s = sub.add_parser("map-register", help="Offline north-up map alignment; no game or pointer input")
    s.add_argument("--source", required=True, help="Reference PNG")
    s.add_argument("--target", required=True, help="Destination PNG")
    s.add_argument("--point", required=True, nargs=2, type=float, metavar=("X", "Y"),
                   help="Absolute reference PNG coordinates")
    s.add_argument("--source-crop", nargs=4, type=int, metavar=("L", "T", "R", "B"))
    s.add_argument("--target-crop", nargs=4, type=int, metavar=("L", "T", "R", "B"))
    s.set_defaults(func=cmd_map_register, offline=True)

    s = sub.add_parser("wumi-receipt", help="Offline verification for one visually reviewed Wumi visit")
    s.add_argument("--site", required=True, help="Stable route ID, not a live map position")
    s.add_argument("--observation", required=True, choices=["discovery", "empty-site", "unverified"])
    s.add_argument("--before-region")
    s.add_argument("--after-region")
    s.add_argument("--before-count", help="Reviewed Wumi found/total before the visit")
    s.add_argument("--after-count", help="Reviewed Wumi found/total after the visit")
    s.add_argument("--before-frame", help="Distinct pre-visit exploration panel PNG")
    s.add_argument("--after-frame", help="Distinct post-visit exploration panel PNG")
    s.set_defaults(func=cmd_wumi_receipt, offline=True)
