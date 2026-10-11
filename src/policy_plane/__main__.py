"""Check a project and print its brief: `python -m policy_plane projects/<tenant>/<project>`."""

import argparse
from datetime import date
from pathlib import Path

from .brief import render_brief
from .loader import PolicyError, freshness, load_project, stale_after
from .testset import generate


def main():
    parser = argparse.ArgumentParser(description="Check project facts and render the call brief")
    parser.add_argument("project", type=Path, help="directory containing project.yaml")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    try:
        tenant, project = load_project(args.project)
    except PolicyError as exc:
        raise SystemExit("Checks failed:\n" + "\n".join(f"- {p}" for p in exc.problems)) from exc

    meta = project.project
    print(f"OK: {meta.name} v{meta.version} ({meta.status}); all checks passed.")
    if project.pricing:
        state = freshness(project.pricing, tenant, args.today)
        until = stale_after(project.pricing, tenant)
        print(f"Prices on {args.today}: {state}; quotable until {until}.")
    open_conflicts = [c.field for c in project.conflicts if c.status == "needs_review"]
    print(f"Open conflicts: {', '.join(open_conflicts) or 'none'}")
    if project.plc and project.plc.review:
        print(f"Review note: {project.plc.review}")
    print(f"Test cases: {len(generate(project, tenant, args.today))}\n")
    print(render_brief(project, tenant, args.today))


if __name__ == "__main__":
    main()
