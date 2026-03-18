#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable


CACHE_DIR_NAME = ".astro_reorg_cache"
IMAGE_EXPORT_EXTS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".tif",
    ".tiff",
}

RAW_DIR_NAMES = {
    "light",
    "lights",
    "dark",
    "darks",
    "bias",
    "biases",
    "_biases",
    "flat",
    "flats",
    "darkflat",
    "darkflats",
    "iiiflats",
    "more_bias",
    "rejected",
}

RAW_KIND_MAP = {
    "light": "lights",
    "lights": "lights",
    "dark": "darks",
    "darks": "darks",
    "bias": "biases",
    "biases": "biases",
    "_biases": "biases",
    "flat": "flats",
    "flats": "flats",
    "darkflat": "darkflats",
    "darkflats": "darkflats",
    "rejected": "rejected",
}

IGNORE_NAMES = {
    ".ds_store",
    ".git",
    "__pycache__",
    "_export",
    CACHE_DIR_NAME,
}

IGNORE_DIRS = {
    "raw",
    "export",
}
EXPORT_DIR_NAMES = {
    "export",
    "exports",
    "exported",
}

SOLAR_MARKERS = ("solar", "sol")
LUNAR_MARKERS = ("lunar", "moon", "luna")

SESSION_HINTS = {
    "seestar",
    "s50",
    "sielce",
    "pogorzelce",
    "mostowka",
    "tmp",
    "again",
    "starnet",
    "iso",
    "both",
    "sub",
}


@dataclass(frozen=True)
class MoveOp:
    kind: str
    src: Path
    dst: Path


@dataclass
class TreeNode:
    children: dict[str, "TreeNode"] = field(default_factory=dict)
    file_count: int = 0
    moved_dir: bool = False


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def simplify(text: str) -> str:
    lowered = strip_accents(text).lower()
    lowered = lowered.replace("_", " ")
    lowered = re.sub(r"\s+", " ", lowered)
    return lowered.strip()


def has_marker(text: str, markers: tuple[str, ...]) -> bool:
    normalized = simplify(text)
    return any(marker in normalized for marker in markers)


def extract_date(text: str) -> str | None:
    match = re.search(r"(20\d{2})[-_ ]?(\d{2})[-_ ]?(\d{2})", text)
    if match:
        return "".join(match.groups())
    return None


def extract_session_date(text: str) -> str | None:
    datetime_patterns = (
        r"(20\d{2})[-_ ]?(\d{2})[-_ ]?(\d{2})[T,_ -]+(\d{2})(\d{2})(\d{2})",
        r"(20\d{2})[-_ ]?(\d{2})[-_ ]?(\d{2})[T,_ -]+(\d{2})(\d{2})",
    )

    for pattern in datetime_patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        year, month, day, hour, minute, *rest = match.groups()
        second = rest[0] if rest else "00"
        stamp = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second))
        if stamp.hour < 12:
            stamp -= timedelta(days=1)
        return stamp.strftime("%Y%m%d")

    return extract_date(text)


def normalize_object_name(name: str) -> str:
    original = re.sub(r"\s+", " ", name.replace("_", " ")).strip()
    if not original:
        return "Unknown"

    collapsed = simplify(original)
    matcher = re.fullmatch(r"(m|ngc|ic|ldn|sh2|sh)\s*[- ]?\s*(\d+[a-z]?)", collapsed)
    if matcher:
        prefix, value = matcher.groups()
        prefix = "Sh2" if prefix in {"sh", "sh2"} else prefix.upper()
        return f"{prefix}{value}" if prefix == "M" else f"{prefix} {value}"

    if collapsed.startswith("m "):
        return "M" + collapsed[2:].replace(" ", "")

    if collapsed.startswith("m") and len(collapsed) > 1 and collapsed[1].isdigit():
        return "M" + collapsed[1:].replace(" ", "")

    return original


def extract_object_from_text(text: str) -> str | None:
    original = re.sub(r"\s+", " ", text.replace("_", " ")).strip()
    if not original:
        return None

    collapsed = simplify(original)
    pair_match = re.search(r"\b(m)\s*(\d+)\s+(m)\s*(\d+)\b", collapsed)
    if pair_match:
        return f"M{pair_match.group(2)}_M{pair_match.group(4)}"

    catalog_match = re.search(r"\b(m|ngc|ic|ldn|sh2|sh|c)\s*[- ]?\s*(\d+[a-z]?)\b", collapsed)
    if catalog_match:
        prefix, value = catalog_match.groups()
        prefix = "Sh2" if prefix in {"sh", "sh2"} else prefix.upper()
        return f"{prefix}{value}" if prefix == "M" else f"{prefix} {value}"

    return None


def clean_place(name: str) -> str:
    if not name:
        return ""
    normalized = simplify(name)
    normalized = re.sub(r"\bseestar\b", "", normalized)
    normalized = re.sub(r"\bs50\b", "", normalized)
    normalized = re.sub(r"(20\d{2})[-_ ]*(\d{2})[-_ ]*(\d{2})", "", normalized)
    normalized = re.sub(r"\b(?:again\d*|starnet|battle|tmp|both|sub|iso\d+)\b", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip(" _-")
    if not normalized:
        return ""
    return "_".join(word.capitalize() for word in normalized.split())


def is_probable_session_dir(name: str) -> bool:
    normalized = simplify(name)
    if extract_date(normalized):
        return True
    return any(hint in normalized for hint in SESSION_HINTS)


def looks_like_media_file(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXPORT_EXTS or path.suffix.lower() in {
        ".fit",
        ".fits",
        ".xisf",
        ".cr2",
        ".cr3",
        ".nef",
        ".arw",
        ".raf",
        ".dng",
        ".mp4",
        ".mov",
        ".avi",
        ".ser",
    }


def detect_raw_kind(text: str) -> str | None:
    normalized = simplify(text)
    if normalized in RAW_KIND_MAP:
        return RAW_KIND_MAP[normalized]

    file_like_patterns = {
        "lights": r"^(?:20\d{2}\s*\d{2}\s*\d{2}\s+)?(?:r\s+)?(?:pp\s+)?light\b",
        "darks": r"^(?:20\d{2}\s*\d{2}\s*\d{2}\s+)?dark\b",
        "biases": r"^(?:20\d{2}\s*\d{2}\s*\d{2}\s+)?bias\b",
        "flats": r"^(?:20\d{2}\s*\d{2}\s*\d{2}\s+)?flat\b",
        "darkflats": r"^(?:20\d{2}\s*\d{2}\s*\d{2}\s+)?darkflat\b",
    }

    for raw_kind, pattern in file_like_patterns.items():
        if re.search(pattern, normalized):
            return raw_kind
    return None


def detect_object_and_session(rel_path: Path, is_dir: bool) -> tuple[str, str]:
    parts = list(rel_path.parts)
    scope_parts = parts if is_dir else parts[:-1]
    date = None
    place = None
    seestar = any(simplify(part) == "seestar" for part in parts) or any("s50" in simplify(part) for part in parts)

    if has_marker(rel_path.as_posix(), SOLAR_MARKERS):
        return "sol", "__flat__"

    if has_marker(rel_path.as_posix(), LUNAR_MARKERS):
        return "luna", "__flat__"

    object_name = None

    if parts and simplify(parts[0]) == "seestar":
        for part in scope_parts[1:]:
            normalized = simplify(part)
            part_session_date = extract_session_date(part)
            if part_session_date or normalized in {"lunar video", "lunar photo"}:
                if part_session_date:
                    date = part_session_date
                    place = clean_place(part)
                continue
            if part.lower() in IGNORE_NAMES or normalized in IGNORE_DIRS:
                continue
            if normalized in RAW_DIR_NAMES or normalized == "rejected":
                continue
            object_name = normalize_object_name(part)
            break
    else:
        if parts:
            object_name = normalize_object_name(parts[0])
        for part in scope_parts[1:]:
            normalized = simplify(part)
            found_date = extract_session_date(part)
            if found_date and not date:
                date = found_date
                place = clean_place(part)
                if "seestar" in normalized:
                    seestar = True
                continue
            if normalized in RAW_DIR_NAMES or normalized == "rejected":
                continue

    if not object_name:
        stem = extract_object_from_text(rel_path.stem) or normalize_object_name(rel_path.stem)
        object_name = stem if stem != "Unknown" else "Unsorted"

    if not date:
        for part in reversed(scope_parts):
            found_date = extract_session_date(part)
            if found_date:
                date = found_date
                break

    return object_name, session_name(date, place, seestar)


def session_name(date: str | None, place: str | None, seestar: bool) -> str:
    if not date:
        return "unknown_date"
    name = f"{date}_{place}" if place else date
    if seestar:
        name += "_s50"
    return name


def is_export_file(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXPORT_EXTS


def is_export_path(rel_path: Path) -> bool:
    if is_export_file(rel_path):
        return True
    return any(simplify(part) in EXPORT_DIR_NAMES for part in rel_path.parts)


def detect_raw_kind_for_file(rel_path: Path) -> str | None:
    for part in rel_path.parts:
        raw_kind = detect_raw_kind(part)
        if raw_kind:
            return raw_kind
    return detect_raw_kind(rel_path.stem)


def target_base(destination_root: Path, object_name: str, session: str) -> Path:
    if object_name in {"luna", "sol"}:
        return destination_root / object_name
    if session == "unknown_date":
        return destination_root / object_name
    return destination_root / object_name / session


def build_file_destination(destination_root: Path, rel_path: Path) -> Path:
    object_name, session = detect_object_and_session(rel_path, is_dir=False)
    base = target_base(destination_root, object_name, session)
    raw_kind = detect_raw_kind_for_file(rel_path)

    if is_export_path(rel_path):
        return base / "export" / rel_path.name
    if raw_kind:
        return base / "raw" / raw_kind / rel_path.name
    return base / rel_path.name


def build_dir_destination(destination_root: Path, rel_path: Path) -> Path:
    object_name, session = detect_object_and_session(rel_path, is_dir=True)
    base = target_base(destination_root, object_name, session)
    return base / rel_path.name


def should_capture_unknown_dir(rel_path: Path) -> bool:
    name = rel_path.name
    normalized = simplify(name)

    if name.lower() in IGNORE_NAMES:
        return False
    if normalized in IGNORE_DIRS:
        return False
    if normalized in EXPORT_DIR_NAMES:
        return False
    if normalized in RAW_DIR_NAMES or normalized == "rejected":
        return False
    if len(rel_path.parts) == 1:
        return False
    if simplify(rel_path.parts[0]) == "seestar" and len(rel_path.parts) <= 3:
        return False
    if is_probable_session_dir(name):
        return False
    if len(rel_path.parts) == 2:
        return False
    return True


def should_skip_file(rel_path: Path) -> bool:
    if rel_path.name.lower() in IGNORE_NAMES:
        return True
    if any(part.lower() in IGNORE_NAMES for part in rel_path.parts):
        return True
    return not looks_like_media_file(rel_path)


def unique_destination(dest: Path, planned: set[Path]) -> Path:
    candidate = dest
    counter = 1
    while candidate in planned or candidate.exists():
        suffix = "".join(candidate.suffixes)
        stem = candidate.name[: -len(suffix)] if suffix else candidate.name
        candidate = candidate.with_name(f"{stem}__dup{counter}{suffix}")
        counter += 1
    return candidate


def plan_moves(source_root: Path, destination_root: Path) -> list[MoveOp]:
    moves: list[MoveOp] = []
    planned_destinations: set[Path] = set()

    for current_dir, dirnames, filenames in os.walk(source_root, topdown=True):
        current_path = Path(current_dir)
        rel_current = current_path.relative_to(source_root)

        filtered_dirs: list[str] = []
        for dirname in dirnames:
            if dirname.lower() in IGNORE_NAMES:
                continue

            child_rel = rel_current / dirname if rel_current != Path(".") else Path(dirname)
            if should_capture_unknown_dir(child_rel):
                src = source_root / child_rel
                dst = unique_destination(build_dir_destination(destination_root, child_rel), planned_destinations)
                moves.append(MoveOp(kind="dir", src=src, dst=dst))
                planned_destinations.add(dst)
                continue

            filtered_dirs.append(dirname)

        dirnames[:] = filtered_dirs

        for filename in filenames:
            rel_path = rel_current / filename if rel_current != Path(".") else Path(filename)
            if should_skip_file(rel_path):
                continue

            src = source_root / rel_path
            dst = unique_destination(build_file_destination(destination_root, rel_path), planned_destinations)
            moves.append(MoveOp(kind="file", src=src, dst=dst))
            planned_destinations.add(dst)

    moves.sort(key=lambda op: (op.kind != "dir", len(op.src.parts), str(op.src)))
    return moves


def summarize(moves: Iterable[MoveOp]) -> dict[str, int]:
    summary = {"files": 0, "dirs": 0}
    for move in moves:
        summary[f"{move.kind}s"] += 1
    return summary


def cache_dir(destination_root: Path) -> Path:
    return destination_root / CACHE_DIR_NAME


def make_manifest_path(destination_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return cache_dir(destination_root) / f"reorg-{stamp}.json"


def make_journal_path(manifest_path: Path) -> Path:
    return manifest_path.with_suffix(".completed.jsonl")


def write_manifest(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def append_journal_entry(path: Path, move: MoveOp) -> None:
    entry = {"kind": move.kind, "src": str(move.src), "dst": str(move.dst)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def manifest_from_moves(source_root: Path, destination_root: Path, moves: list[MoveOp], journal_path: Path) -> dict:
    return {
        "source_root": str(source_root),
        "destination_root": str(destination_root),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "planned",
        "journal_path": str(journal_path),
        "moves": [
            {
                "kind": move.kind,
                "src": str(move.src),
                "dst": str(move.dst),
            }
            for move in moves
        ],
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


def prune_empty_dirs(root: Path) -> None:
    for current_dir, _, _ in os.walk(root, topdown=False):
        current_path = Path(current_dir)
        if current_path == root:
            continue
        try:
            current_path.rmdir()
        except OSError:
            continue


def apply_moves(source_root: Path, destination_root: Path, moves: list[MoveOp], manifest_path: Path, *, verbose: bool = False) -> None:
    journal_path = make_journal_path(manifest_path)
    manifest = manifest_from_moves(source_root, destination_root, moves, journal_path)
    manifest["status"] = "running"
    write_manifest(manifest_path, manifest)
    if journal_path.exists():
        journal_path.unlink()

    total = len(moves)
    for index, move in enumerate(moves, start=1):
        ensure_parent(move.dst)
        shutil.move(str(move.src), str(move.dst))
        append_journal_entry(journal_path, move)
        if verbose:
            print(f"[{index}/{total}] {move.src} -> {move.dst}")
        else:
            print_progress(index, total, "Applying moves")

    prune_empty_dirs(source_root)
    manifest["status"] = "completed"
    manifest["completed_count"] = total
    write_manifest(manifest_path, manifest)


def cleanup_empty_dirs(path: Path, stop_at: Path) -> None:
    current = path
    while current != stop_at and current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def latest_manifest(destination_root: Path) -> Path | None:
    manifest_dir = cache_dir(destination_root)
    if not manifest_dir.exists():
        return None
    manifests = sorted(manifest_dir.glob("reorg-*.json"))
    return manifests[-1] if manifests else None


def read_completed_moves(manifest: dict) -> list[MoveOp]:
    journal_path = Path(manifest["journal_path"])
    if journal_path.exists():
        completed: list[MoveOp] = []
        for line in journal_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            completed.append(MoveOp(kind=entry["kind"], src=Path(entry["src"]), dst=Path(entry["dst"])))
        return completed

    moves = manifest.get("moves", [])
    return [MoveOp(kind=move["kind"], src=Path(move["src"]), dst=Path(move["dst"])) for move in moves]


def undo_moves(manifest_path: Path, *, verbose: bool = False) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    destination_root = Path(manifest["destination_root"]).resolve()
    completed = read_completed_moves(manifest)
    total = len(completed)

    for index, move in enumerate(reversed(completed), start=1):
        if not move.dst.exists():
            if verbose:
                print(f"[{index}/{total}] skipping missing destination {move.dst}")
            else:
                print_progress(index, total, "Undoing moves")
            continue

        ensure_parent(move.src)
        shutil.move(str(move.dst), str(move.src))
        cleanup_empty_dirs(move.dst.parent, destination_root)
        if verbose:
            print(f"[{index}/{total}] {move.dst} -> {move.src}")
        else:
            print_progress(index, total, "Undoing moves")

    manifest["status"] = "undone"
    write_manifest(manifest_path, manifest)


def build_tree_from_moves(destination_root: Path, moves: list[MoveOp]) -> TreeNode:
    root = TreeNode()
    for move in moves:
        rel_dst = move.dst.relative_to(destination_root)
        if move.kind == "dir":
            node = root
            for part in rel_dst.parts:
                node = node.children.setdefault(part, TreeNode())
            node.moved_dir = True
            continue

        node = root
        for part in rel_dst.parts[:-1]:
            node = node.children.setdefault(part, TreeNode())
        node.file_count += 1
    return root


def render_plan_tree(root: TreeNode, title: str) -> str:
    lines = [title, "=" * len(title), ""]

    def walk(node: TreeNode, prefix: str) -> None:
        items = sorted(node.children.items(), key=lambda item: item[0].lower())
        for index, (name, child) in enumerate(items):
            is_last = index == len(items) - 1
            branch = "└── " if is_last else "├── "
            notes: list[str] = []
            if child.file_count:
                notes.append(f"{child.file_count} files")
            if child.moved_dir:
                notes.append("moved dir")
            suffix = f" ({', '.join(notes)})" if notes else ""
            lines.append(prefix + branch + name + suffix)
            child_prefix = prefix + ("    " if is_last else "│   ")
            walk(child, child_prefix)

    walk(root, "")
    return "\n".join(lines).rstrip() + "\n"


def validate_roots(source_root: Path, destination_root: Path, *, require_destination_exists: bool) -> str | None:
    if not source_root.exists() or not source_root.is_dir():
        return f"error: source {source_root} is not a directory"
    if require_destination_exists and (not destination_root.exists() or not destination_root.is_dir()):
        return f"error: destination {destination_root} is not a directory"
    if destination_root.exists() and not destination_root.is_dir():
        return f"error: destination {destination_root} is not a directory"
    if source_root == destination_root:
        return "error: source and destination must be different directories"
    if destination_root.is_relative_to(source_root):
        return "error: destination cannot be inside the source directory"
    if source_root.is_relative_to(destination_root):
        return "error: source cannot be inside the destination directory"
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reorganize an astrophotography import folder into an existing organized library."
    )
    parser.add_argument("source", help="Directory containing a new session or unorganized files.")
    parser.add_argument("destination", help="Organized library directory to receive the files.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--simulate", action="store_true", help="Print the planned destination tree without moving files.")
    mode.add_argument("--apply", action="store_true", help="Move files from source into destination.")
    mode.add_argument(
        "--undo",
        nargs="?",
        const="LATEST",
        metavar="MANIFEST",
        help="Undo a previous apply using a manifest path or the latest manifest in the destination cache.",
    )
    parser.add_argument("--verbose", action="store_true", help="Print every move instead of a compact progress bar.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source_root = Path(args.source).resolve()
    destination_root = Path(args.destination).resolve()

    if args.undo:
        if not destination_root.exists() or not destination_root.is_dir():
            print(f"error: destination {destination_root} is not a directory", file=sys.stderr)
            return 1
        manifest_path = latest_manifest(destination_root) if args.undo == "LATEST" else Path(args.undo).resolve()
        if manifest_path is None or not manifest_path.exists():
            print("error: no manifest found to undo", file=sys.stderr)
            return 1
        undo_moves(manifest_path, verbose=args.verbose)
        print(f"Undo completed using {manifest_path}")
        return 0

    error = validate_roots(source_root, destination_root, require_destination_exists=False)
    if error:
        print(error, file=sys.stderr)
        return 1

    moves = plan_moves(source_root, destination_root)
    summary = summarize(moves)

    if not args.apply:
        title = f"Planned destination tree for {source_root.name} -> {destination_root}"
        print(render_plan_tree(build_tree_from_moves(destination_root, moves), title), end="")
        print(f"Planned moves: {summary['files']} files, {summary['dirs']} directories")
        return 0

    if not moves:
        print("No moves planned.")
        return 0

    manifest_path = make_manifest_path(destination_root)
    apply_moves(source_root, destination_root, moves, manifest_path, verbose=args.verbose)
    print(f"Applied {summary['files']} file moves and {summary['dirs']} directory moves.")
    print(f"Undo manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
