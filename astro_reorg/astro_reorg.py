#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

import preview_astro_reorg as preview


CACHE_DIR_NAME = ".astro_reorg_cache"


@dataclass(frozen=True)
class MoveOp:
    kind: str
    src: Path
    dst: Path


def is_raw_dir_name(name: str) -> bool:
    return preview.simplify(name) in preview.RAW_DIR_NAMES


def is_export_file(path: Path) -> bool:
    return path.suffix.lower() in preview.IMAGE_EXPORT_EXTS


def detect_raw_kind_for_file(rel_path: Path) -> str | None:
    for part in rel_path.parts:
        raw_kind = preview.detect_raw_kind(part)
        if raw_kind:
            return raw_kind
    return preview.detect_raw_kind(rel_path.stem)


def target_base(root: Path, object_name: str, session: str) -> Path:
    if object_name in {"luna", "sol"}:
        return root / object_name
    if session == "unknown_date":
        return root / object_name
    return root / object_name / session


def build_file_destination(root: Path, rel_path: Path) -> Path | None:
    object_name, session = preview.detect_object_and_session(rel_path, is_dir=False)
    base = target_base(root, object_name, session)
    raw_kind = detect_raw_kind_for_file(rel_path)

    if is_export_file(rel_path):
        return base / "export" / rel_path.name
    if raw_kind:
        return base / "raw" / raw_kind / rel_path.name
    return base / rel_path.name


def should_capture_unknown_dir(rel_path: Path) -> bool:
    name = rel_path.name
    normalized = preview.simplify(name)

    if name.lower() in preview.IGNORE_NAMES:
        return False
    if normalized in preview.IGNORE_DIRS:
        return False
    if normalized in preview.RAW_DIR_NAMES or normalized == "rejected":
        return False
    if len(rel_path.parts) == 1:
        return False
    if preview.simplify(rel_path.parts[0]) == "seestar" and len(rel_path.parts) <= 3:
        return False
    if preview.is_probable_session_dir(name):
        return False
    if len(rel_path.parts) == 2:
        return False
    return True


def build_dir_destination(root: Path, rel_path: Path) -> Path:
    object_name, session = preview.detect_object_and_session(rel_path, is_dir=True)
    base = target_base(root, object_name, session)
    return base / rel_path.name


def unique_destination(dest: Path, planned: set[Path]) -> Path:
    candidate = dest
    counter = 1
    while candidate in planned or candidate.exists():
        suffix = "".join(candidate.suffixes)
        stem = candidate.name[: -len(suffix)] if suffix else candidate.name
        candidate = candidate.with_name(f"{stem}__dup{counter}{suffix}")
        counter += 1
    return candidate


def should_skip_file(rel_path: Path) -> bool:
    if rel_path.name.lower() in preview.IGNORE_NAMES:
        return True
    if any(part.lower() in preview.IGNORE_NAMES for part in rel_path.parts):
        return True
    return not preview.looks_like_media_file(rel_path)


def plan_moves(root: Path) -> list[MoveOp]:
    moves: list[MoveOp] = []
    planned_destinations: set[Path] = set()

    for current_dir, dirnames, filenames in os.walk(root, topdown=True):
        current_path = Path(current_dir)
        rel_current = current_path.relative_to(root)

        filtered_dirs: list[str] = []
        for dirname in dirnames:
            if dirname.lower() in preview.IGNORE_NAMES:
                continue

            child_rel = rel_current / dirname if rel_current != Path(".") else Path(dirname)
            if should_capture_unknown_dir(child_rel):
                src = root / child_rel
                dst = unique_destination(build_dir_destination(root, child_rel), planned_destinations)
                if src != dst:
                    moves.append(MoveOp(kind="dir", src=src, dst=dst))
                    planned_destinations.add(dst)
                continue

            filtered_dirs.append(dirname)

        dirnames[:] = filtered_dirs

        for filename in filenames:
            rel_path = rel_current / filename if rel_current != Path(".") else Path(filename)
            if should_skip_file(rel_path):
                continue

            src = root / rel_path
            dst = build_file_destination(root, rel_path)
            dst = unique_destination(dst, planned_destinations)
            if src == dst:
                continue

            moves.append(MoveOp(kind="file", src=src, dst=dst))
            planned_destinations.add(dst)

    moves.sort(key=lambda op: (str(op.src).count(os.sep), str(op.src)))
    return moves


def summarize(moves: Iterable[MoveOp]) -> dict[str, int]:
    summary = {"files": 0, "dirs": 0}
    for move in moves:
        if move.kind == "dir":
            summary["dirs"] += 1
        else:
            summary["files"] += 1
    return summary


def cache_dir(root: Path) -> Path:
    return root / CACHE_DIR_NAME


def make_manifest_path(root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return cache_dir(root) / f"reorg-{stamp}.json"


def write_manifest(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def manifest_from_moves(root: Path, moves: list[MoveOp]) -> dict:
    return {
        "root": str(root),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "planned",
        "moves": [
            {
                "kind": move.kind,
                "src": str(move.src),
                "dst": str(move.dst),
            }
            for move in moves
        ],
        "completed": [],
    }


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def print_progress(current: int, total: int, label: str) -> None:
    if total <= 0:
        return
    width = 30
    filled = int(width * current / total)
    bar = "#" * filled + "-" * (width - filled)
    print(f"\r{label}: [{bar}] {current}/{total}", end="", file=sys.stderr, flush=True)
    if current == total:
        print(file=sys.stderr, flush=True)


def apply_moves(root: Path, moves: list[MoveOp], manifest_path: Path, *, verbose: bool = False) -> None:
    manifest = manifest_from_moves(root, moves)
    manifest["status"] = "running"
    write_manifest(manifest_path, manifest)

    total = len(moves)

    for index, move in enumerate(moves, start=1):
        ensure_parent(move.dst)
        shutil.move(str(move.src), str(move.dst))
        manifest["completed"].append(
            {
                "kind": move.kind,
                "src": str(move.src),
                "dst": str(move.dst),
            }
        )
        write_manifest(manifest_path, manifest)
        if verbose:
            print(f"[{index}/{total}] {move.src.relative_to(root)} -> {move.dst.relative_to(root)}")
        else:
            print_progress(index, total, "Applying moves")

    manifest["status"] = "completed"
    write_manifest(manifest_path, manifest)


def cleanup_empty_dirs(path: Path, stop_at: Path) -> None:
    current = path
    while current != stop_at and current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def latest_manifest(root: Path) -> Path | None:
    manifest_dir = cache_dir(root)
    if not manifest_dir.exists():
        return None
    manifests = sorted(manifest_dir.glob("reorg-*.json"))
    return manifests[-1] if manifests else None


def undo_moves(manifest_path: Path, *, verbose: bool = False) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = Path(manifest["root"]).resolve()
    completed = manifest.get("completed", [])
    total = len(completed)

    for index, move in enumerate(reversed(completed), start=1):
        src = Path(move["src"])
        dst = Path(move["dst"])
        if not dst.exists():
            if verbose:
                print(f"[{index}/{total}] skipping missing destination {dst.relative_to(root)}")
            else:
                print_progress(index, total, "Undoing moves")
            continue
        ensure_parent(src)
        shutil.move(str(dst), str(src))
        cleanup_empty_dirs(dst.parent, root)
        if verbose:
            print(f"[{index}/{total}] {dst.relative_to(root)} -> {src.relative_to(root)}")
        else:
            print_progress(index, total, "Undoing moves")

    manifest["status"] = "undone"
    write_manifest(manifest_path, manifest)


def print_dry_run(root: Path, moves: list[MoveOp]) -> None:
    summary = summarize(moves)
    print(f"Dry run for {root}")
    print(f"Planned moves: {summary['files']} files, {summary['dirs']} directories")
    print()
    for move in moves[:200]:
        print(f"{move.src.relative_to(root)} -> {move.dst.relative_to(root)}")
    if len(moves) > 200:
        print()
        print(f"... {len(moves) - 200} more moves omitted")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reorganize astrophotography files with undo support.")
    parser.add_argument("root", nargs="?", default=".", help="Astro library root. Defaults to the current directory.")
    parser.add_argument("--apply", action="store_true", help="Apply planned moves. Default is dry run.")
    parser.add_argument("--undo", nargs="?", const="LATEST", help="Undo a previous apply using a manifest path or the latest manifest.")
    parser.add_argument("--verbose", action="store_true", help="Print every move instead of a compact progress bar.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = Path(args.root).resolve()

    if not root.is_dir():
        print(f"error: {root} is not a directory")
        return 1

    if args.undo:
        manifest_path = latest_manifest(root) if args.undo == "LATEST" else Path(args.undo).resolve()
        if manifest_path is None or not manifest_path.exists():
            print("error: no manifest found to undo")
            return 1
        undo_moves(manifest_path, verbose=args.verbose)
        print(f"Undo completed using {manifest_path}")
        return 0

    moves = plan_moves(root)
    if not args.apply:
        print_dry_run(root, moves)
        return 0

    manifest_path = make_manifest_path(root)
    apply_moves(root, moves, manifest_path, verbose=args.verbose)
    summary = summarize(moves)
    print(f"Applied {summary['files']} file moves and {summary['dirs']} directory moves.")
    print(f"Undo manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
