# Astro Reorg

Single helper script for reorganizing an astrophotography library into a more consistent folder structure.

## Script

`astro_reorg.py`

- Takes a source directory with a new session or unorganized data.
- Moves recognized files into a separate organized destination library.
- Simulates the planned destination tree with `--simulate` or by default when `--apply` is not used.
- Writes a manifest and completion log into `DESTINATION/.astro_reorg_cache/` so the last run, or a specific run, can be undone later.

## Expected Structure

The script tries to normalize files into a layout like:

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

Simulate the destination tree:

```bash
python3 astro_reorg.py /path/to/import /path/to/library --simulate
```

Simulation is also the default mode:

```bash
python3 astro_reorg.py /path/to/import /path/to/library
```

Apply changes into an existing organized library:

```bash
python3 astro_reorg.py /path/to/import /path/to/library --apply
```

Undo the latest apply:

```bash
python3 astro_reorg.py /path/to/import /path/to/library --undo
```

Undo a specific manifest:

```bash
python3 astro_reorg.py /path/to/import /path/to/library --undo /path/to/library/.astro_reorg_cache/reorg-YYYYMMDD-HHMMSS.json
```

Verbose apply or undo:

```bash
python3 astro_reorg.py /path/to/import /path/to/library --apply --verbose
python3 astro_reorg.py /path/to/import /path/to/library --undo --verbose
```

## Notes

- Real apply and undo runs can still take a long time on larger libraries, especially when many large files are being moved.
- Non-verbose runs now show a compact progress bar so it is clear the process is still running.
- Use `--verbose` if you want each move printed to the terminal.
- The manifest and completion log in `.astro_reorg_cache/` are the recovery records for undo, so they should be kept.
- The earlier slow behavior was mainly caused by rewriting a large JSON manifest after every move. The script now writes the manifest once and appends lightweight completion entries during the run.
