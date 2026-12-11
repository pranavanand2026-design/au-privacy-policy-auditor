"""Command line entry point: `ppauditor ingest <url-or-file>`."""

from __future__ import annotations

import argparse
import json
import sys

from .ingest import IngestError, ingest, save_snapshot
from .requirements import REQUIREMENTS, get_requirement
from .segment import format_passages, segment


def _cmd_ingest(args: argparse.Namespace) -> int:
    try:
        snapshot = ingest(args.source, respect_robots=not args.ignore_robots)
    except IngestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    passages = segment(snapshot, max_chars=args.max_chars)
    if args.out:
        folder = save_snapshot(snapshot, args.out)
        (folder / "passages.json").write_text(
            json.dumps([p.model_dump() for p in passages], indent=2), encoding="utf-8"
        )
        print(f"saved snapshot to {folder}", file=sys.stderr)
    if args.json:
        print(json.dumps([p.model_dump() for p in passages], indent=2))
    else:
        print(f"# {snapshot.source}")
        print(f"# {snapshot.content_type}, sha256 {snapshot.text_sha256}, {len(passages)} passages")
        print()
        print(format_passages(passages))
    return 0


def _cmd_assess(args: argparse.Namespace) -> int:
    import asyncio

    from .assess import AssessError, assess, build_prompt
    from .verify import verify

    try:
        requirement = get_requirement(args.requirement)
        snapshot = ingest(args.source, respect_robots=not args.ignore_robots)
    except (KeyError, IngestError) as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 1
    passages = segment(snapshot)

    if args.dry_run:
        # Show exactly what would be sent, without calling (or paying for) Matilda.
        print(build_prompt(requirement, passages))
        return 0

    from matilda_agent_sdk import Runner

    from .client import make_client
    from .config import ConfigError, load_settings

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    async def run() -> int:
        async with make_client(settings) as client:
            try:
                result = await assess(
                    Runner(client), snapshot, passages, requirement, purpose=args.purpose
                )
            except AssessError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        checked = verify(result, passages)
        print(checked.model_dump_json(indent=2, exclude={"assessment": {"prompt"}}))
        return 0

    return asyncio.run(run())


def _cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve

    print(f"Open http://{args.host}:{args.port} in your browser", file=sys.stderr)
    serve(host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ppauditor")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="Fetch a policy and print its numbered passages")
    p_ingest.add_argument("source", help="Policy URL, or a local HTML, PDF or text file")
    p_ingest.add_argument("--out", help="Folder to save the snapshot in (e.g. snapshots/)")
    p_ingest.add_argument("--json", action="store_true", help="Print passages as JSON")
    p_ingest.add_argument("--max-chars", type=int, default=1200, help="Longest passage size")
    p_ingest.add_argument(
        "--ignore-robots", action="store_true", help="Fetch even if robots.txt disallows it"
    )
    p_ingest.set_defaults(func=_cmd_ingest)

    p_assess = sub.add_parser("assess", help="Ask Matilda for a verdict on one requirement")
    p_assess.add_argument("source", help="Policy URL, or a local HTML, PDF or text file")
    p_assess.add_argument(
        "--requirement",
        "-r",
        default="1.4(e)",
        choices=[r.id for r in REQUIREMENTS],
        help="Requirement to check (default 1.4(e), complaints)",
    )
    p_assess.add_argument(
        "--dry-run", action="store_true", help="Print the prompt instead of calling Matilda"
    )
    p_assess.add_argument(
        "--purpose",
        default="general",
        choices=["general", "analysis"],
        help="Matilda agent purpose; 'analysis' uses deep response mode",
    )
    p_assess.add_argument("--ignore-robots", action="store_true")
    p_assess.set_defaults(func=_cmd_assess)

    p_serve = sub.add_parser("serve", help="Start the web interface")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=_cmd_serve)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
