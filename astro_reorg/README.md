# Astro Reorg

Small helper scripts for reorganizing an astrophotography library into a more consistent folder structure.

## Scripts

`preview_astro_reorg.py`

- Scans a library and prints a preview of the target structure.
- Groups files by detected object and session date.
- Separates likely raw frames into `raw/<kind>` buckets and exported images into `export/`.
- Does not modify anything.

`astro_reorg.py`

- Plans file and directory moves using the same detection logic as the preview script.
- Runs as a dry run by default.
- Can apply the moves with `--apply`.
- Writes a manifest into `.astro_reorg_cache/` so the last run, or a specific run, can be undone later.

## Expected Structure

The scripts try to normalize files into a layout like:

```text
M31/
  20250115_Mostowka_s50/
    raw/
      lights/
      darks/
      flats/
      biases/
    export/
```

Special flat buckets are also used for solar and lunar material:

```text
sol/
luna/
```

## Usage

Preview only:

```bash
python3 preview_astro_reorg.py .
```

Dry run with planned moves:

```bash
python3 astro_reorg.py .
```

Apply changes:

```bash
python3 astro_reorg.py . --apply
```

Undo the latest apply:

```bash
python3 astro_reorg.py . --undo
```

Undo a specific manifest:

```bash
python3 astro_reorg.py . --undo .astro_reorg_cache/reorg-YYYYMMDD-HHMMSS.json
```

Verbose apply or undo:

```bash
python3 astro_reorg.py . --apply --verbose
python3 astro_reorg.py . --undo --verbose
```

## Notes

- Real apply and undo runs can take a long time on larger libraries, especially when many large files are being moved.
- Non-verbose runs now show a compact progress bar so it is clear the process is still running.
- Use `--verbose` if you want each move printed to the terminal.
- The manifest in `.astro_reorg_cache/` is the recovery record for undo, so it should be kept.
