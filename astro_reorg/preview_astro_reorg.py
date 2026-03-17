#!/usr/bin/env python3

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path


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
    ".astro_reorg_cache",
}

IGNORE_DIRS = {
    "raw",
    "export",
}

SOLAR_MARKERS = ("solar", "sol")
LUNAR_MARKERS = ("lunar", "moon", "luna")

SESSION_HINTS = {
    "seestar",
    "s50",
    "sielce",
    "pogorzelce",
    "mostowka",
    "mostowka",
    "tmp",
    "again",
    "starnet",
    "iso",
    "both",
    "sub",
}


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
    simplified = simplify(name)
    simplified = re.sub(r"\bseestar\b", "", simplified)
    simplified = re.sub(r"\bs50\b", "", simplified)
    simplified = re.sub(r"(20\d{2})\s*(\d{2})\s*(\d{2})", "", simplified)
    simplified = re.sub(r"\b(?:again\d*|starnet|battle|tmp|both|sub|iso\d+)\b", "", simplified)
    simplified = re.sub(r"\s+", " ", simplified).strip(" _-")
    if not simplified:
        return ""
    words = [word.capitalize() for word in simplified.split()]
    return "_".join(words)


def is_probable_session_dir(name: str) -> bool:
    normalized = simplify(name)
    if extract_date(normalized):
        return True
    return any(hint in normalized for hint in SESSION_HINTS)


@dataclass
class SessionPreview:
    raw_children: set[str] = field(default_factory=set)
    session_files: list[str] = field(default_factory=list)
    export_files: list[str] = field(default_factory=list)

    def labels(self) -> list[str]:
        labels: list[str] = []
        if self.raw_children:
            labels.append("raw")
        if self.export_files:
            labels.append("export")
        if self.session_files:
            labels.append(f"files ({len(self.session_files)})")
        return labels


def build_tree(paths: list[str], prefix: str = "") -> list[str]:
    lines: list[str] = []
    for index, item in enumerate(paths):
        branch = "└── " if index == len(paths) - 1 else "├── "
        lines.append(prefix + branch + item)
    return lines


def render_bucket_children(preview: SessionPreview, prefix: str, has_following_siblings: bool = False) -> list[str]:
    lines: list[str] = []

    siblings: list[tuple[str, list[str] | None]] = []
    if preview.raw_children:
        siblings.append(("raw", sorted(preview.raw_children)))
    if preview.export_files:
        siblings.append(("export", None))
    if preview.session_files:
        siblings.append((f"files ({len(preview.session_files)})", None))

    for idx, (label, children) in enumerate(siblings):
        is_last_local = idx == len(siblings) - 1
        is_last = is_last_local and not has_following_siblings
        branch = "└── " if is_last else "├── "
        lines.append(prefix + branch + label)
        if not children:
            continue
        child_prefix = prefix + ("    " if is_last else "│   ")
        for child_index, child in enumerate(children):
            child_branch = "└── " if child_index == len(children) - 1 else "├── "
            lines.append(child_prefix + child_branch + child)

    return lines


def session_name(date: str | None, place: str | None, seestar: bool) -> str:
    if not date:
        return "unknown_date"
    if place:
        name = f"{date}_{place}"
    else:
        name = date
    if seestar:
        name += "_s50"
    return name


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


def classify_path(root: Path, rel_path: Path, previews: dict[str, dict[str, SessionPreview]]) -> None:
    name = rel_path.name
    if name.lower() in IGNORE_NAMES:
        return

    if any(part.lower() in IGNORE_NAMES for part in rel_path.parts):
        return

    if rel_path.is_dir():
        normalized = simplify(name)
        if normalized in IGNORE_DIRS:
            return
        if normalized in RAW_DIR_NAMES or normalized == "rejected":
            return
        if len(rel_path.parts) == 1:
            return
        if simplify(rel_path.parts[0]) == "seestar" and len(rel_path.parts) <= 3:
            return
        if is_probable_session_dir(name):
            return
        if len(rel_path.parts) == 2:
            return
        object_name, session = detect_object_and_session(rel_path, is_dir=True)
        previews[object_name][session].session_files.append(name + "/")
        return

    if not looks_like_media_file(root / rel_path):
        return

    object_name, session = detect_object_and_session(rel_path, is_dir=False)
    bucket = previews[object_name][session]
    lower_name = name.lower()

    if Path(name).suffix.lower() in IMAGE_EXPORT_EXTS:
        bucket.export_files.append(name)
        return

    parent_norms = {simplify(part) for part in rel_path.parts}
    raw_kind = None
    for part in rel_path.parts:
        raw_kind = detect_raw_kind(part)
        if raw_kind:
            break

    if not raw_kind:
        raw_kind = detect_raw_kind(rel_path.stem)

    if raw_kind:
        file_date = extract_session_date(rel_path.name)
        if session == "unknown_date" and file_date:
            bucket = previews[object_name][session_name(file_date, None, False)]
        bucket.raw_children.add(raw_kind)
        return

    bucket.session_files.append(name)


def render_preview(previews: dict[str, dict[str, SessionPreview]]) -> str:
    lines = ["Astro Reorganization Preview", "============================", ""]

    object_names = sorted(previews, key=lambda item: (item not in {"luna", "sol"}, item.lower()))

    for object_name in object_names:
        if object_name in {"luna", "sol"}:
            flat_bucket = previews[object_name].get("__flat__", SessionPreview())
            notes: list[str] = []
            if flat_bucket.export_files:
                notes.append(f"exports {len(flat_bucket.export_files)}")
            if flat_bucket.session_files:
                notes.append(f"other files {len(flat_bucket.session_files)}")
            suffix = f"  [flat: {', '.join(notes)}]" if notes else "  [flat]"
            lines.append(f"{object_name}{suffix}")
            lines.append("")
            continue

        lines.append(object_name)
        sessions = previews[object_name]
        unknown_bucket = sessions.get("unknown_date")
        ordered_sessions = sorted(session for session in sessions if session not in {"__flat__", "unknown_date"})

        if unknown_bucket:
            for line in render_bucket_children(unknown_bucket, "", has_following_siblings=bool(ordered_sessions)):
                lines.append(line)

        for s_index, session in enumerate(ordered_sessions):
            branch_offset = 1 if unknown_bucket else 0
            session_index = s_index + branch_offset
            total_entries = len(ordered_sessions) + branch_offset
            session_branch = "└── " if session_index == total_entries - 1 else "├── "
            lines.append(f"{session_branch}{session}")
            preview = sessions[session]
            child_prefix = "    " if session_index == total_entries - 1 else "│   "
            for line in render_bucket_children(preview, child_prefix):
                lines.append(line)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def collect_preview(root: Path) -> dict[str, dict[str, SessionPreview]]:
    previews: dict[str, dict[str, SessionPreview]] = defaultdict(lambda: defaultdict(SessionPreview))
    for path in root.rglob("*"):
        rel_path = path.relative_to(root)
        classify_path(root, rel_path, previews)
    return previews


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview the target astrophotography folder tree.")
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Astro library root to scan. Defaults to the current directory.",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists() or not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 1

    previews = collect_preview(root)
    try:
        print(render_preview(previews), end="")
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
