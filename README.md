# Description sync (KT)

Aligns the BigQuery table, view and column descriptions and the `pipeline` label of one data
product with what TDS (Aaditya Jhawar's team) wants, in the repo `cio-datahub-dsc-etl`.
Done for BILLE (`billing-bille`). Next: p3bill (`billing-p3bill`).

This folder lives outside the repo. The only things that ever change in the repo are the
`schema.json` and `migration.sh` of the product's tables, in a new branch. Nothing is committed or
pushed by the tool: you review `git diff`, then stage, commit and push yourself.

## Quick start (first time)
1. Open PowerShell and log in to Google Cloud (expires after a while; log in again when `bq` says "Reauthentication failed"):
   ```
   gcloud auth login
   ```
2. Go to this folder:
   ```
   cd <path to>\description-sync
   ```
3. Run the steps below in order, one command at a time, always with `--product <name>` (for example `--product p3bill`).
   Every command prints what it did and what to do next. `python sync.py --help` and
   `python sync.py <step> --help` list the options.
4. `extract` takes about a minute (it reads dv, qa and pr). The other steps are quick.
5. Results are written to `work\<product>\` (extract.json, flags.json, sources.json, `<product>_sheet.tsv`).
   Nothing in the repo changes until step 6 (`apply`).

To start a new product, run `python sync.py init --product <name>`; it asks for the pipeline label and the table list.

## Needs
Python 3.9+, `git`, the `bq` CLI (`gcloud auth login` first), the repo cloned next to this folder
(`..\cio-datahub-dsc-etl`; change `repo_path` in `products/<product>.json` if it is elsewhere).
Everything is run by hand with the scripts and Google Sheets. An AI model (Claude, Gemini or similar) is optional and only used for rows that have no description anywhere (see below).

## Steps (run from this folder)

| # | Command | What it does | Who decides |
|---|---|---|---|
| 0 | `python sync.py init --product p3bill` | Asks for the **pipeline label** (e.g. `billing-p3bill`) and the tables (`dataset.table`, one per line). Writes `products/p3bill.json`. | You |
| 1 | `python sync.py extract --product p3bill` | Reads dv, qa and pr from BigQuery (description, labels, columns), the repo `schema.json`, and every Collibra / AI / BigQuery / Knowledge Catalog description with its score. Prints tables whose live columns differ from the repo. Writes `work/p3bill/extract.json`. | script |
| 2 | `python sync.py flag --product p3bill` | Flags blank, placeholder ("X column from source Y", "Unable to generate"), very short, cut-off and abbreviation-mismatch descriptions, and notes a stronger source description. Writes `work/p3bill/flags.json`. | script |
| 2b | `python sync.py sources --product p3bill` | Finds what feeds each table for the "This table is sourced from ..." sentence: the DAG that loads it names a work view, and the work view descriptions in the repo (`schemas/project_work`) are followed down to the `staging_*` tables. Writes `work/p3bill/sources.json`; the sheet step adds the sentence from it. Tables it cannot trace are listed as UNRESOLVED. | script |
| 3 | optional: your own overrides | Nothing is required here. `sheet` (step 4) already picks the best source (score 70 or more) for every flagged column and leaves the rest as "needs a new description". If you want to override a choice before the sheet is built, save it in `work/p3bill/decisions.json` as `{"dataset.table.column": {"text": "...", "source": "collibra", "score": 100, "note": "..."}}`; the table description key is `dataset.table.(table)`. You can also just fix the row in the sheet. | You |
| 4 | `python sync.py sheet --product p3bill` | Writes `work/p3bill/p3bill_sheet.tsv` in the BILLE tab layout. Open in Notepad, copy, paste into A1 of a new tab. Then format it (below) and send to TDS. | script, then you |
| 5 | TDS review | They answer in the TDS response / Comments columns. Fix the sheet. Download the tab as TSV. | TDS |
| 6 | `python sync.py apply --product p3bill --input final.tsv` | Creates branch `feat-p3bill-metadata-descriptions` (from master; `--new-branch` from another branch), updates `schema.json` and appends one block per table to `migration.sh`. Use `--dry-run` first. Refuses text that breaks the rules below. | script |
| 7 | `python sync.py check --product p3bill` | Decodes every migration block as BigQuery would see it and compares it to `schema.json`; checks the rules, label, line endings and `bash -n`. Must say "no problems". | script |
| 8 | you: `git diff`, stage, commit, push, PR, deploy | | You |
| 9 | `python sync.py verify --product p3bill` | After deploy: reads the raw live text in dv, qa and pr and compares to the repo. | script |

### Sheet formatting (step 4)
Same as the BILLE tab: header dark blue and bold, table rows light blue, wrap text, freeze the
header, filter on. **Yellow** any cell we formed or added context to (new or rewritten
description, new column row), with a Note starting "TDS to confirm" and the basis (which source or
which facts). Rows copied unchanged from a source are not yellow.

### Writing new descriptions (rows marked "needs a new description")
These columns (and tables) have no usable description in BigQuery, Collibra, the AI table or Knowledge
Catalog, so a person must write one. You can write it yourself, or paste the sheet into an AI model
(Claude is recommended; Gemini or another model also works) and ask it to draft the missing ones. Do not paste anything
you are not allowed to share with that tool. Whoever drafts it, give it this context, because a column
name alone is not enough:
1. The table: its name, dataset, current description and the pipeline label.
2. The sibling columns of the same table with their descriptions (shows what the table is about).
3. The "is sourced from" tables (`work/<product>/sources.json`) and the DAG or work view that loads it.
4. The abbreviation list (`bq_abbr_list`). It has wrong entries (for example `rm`, `pi`, `sec`, `mb`), so
   treat it as a hint and check against the table's other columns.
5. Descriptions of the same column name in sibling tables of the product, if any.
6. The format rules below, and no invented facts: if the meaning is unclear, leave it for TDS.

Example prompt:
> Here is a table from the p3bill billing data product: <table + current description>. Its columns and
> descriptions are: <list>. It is loaded from <sources>. Write a description for each row marked "needs a
> new description". Each must start "This column contains ...", be one or two sentences, expand
> abbreviations using the other columns as context (not the abbreviation list alone), and say nothing you
> cannot support from this context. Return a table of column name and description.

Then check every draft yourself against the table's context, paste it into the "Proposed value" column,
set "Winning source" to the model used, colour the cell yellow and start the Note with "TDS to confirm"
plus the basis. A draft is a proposal: TDS confirms it like any other formed description.

## Rules for the text (apply enforces them)
- Table: starts `This table contains ...`; view: `This view contains ...`; column: `This column contains ...`.
- `This table is sourced from <staging table>.` goes on its own line with a blank line before it.
- Line breaks go before each item of a numbered list, before `EXAMPLES`, `COMMENTS:` and similar sections.
- No "needs TDS review" wording in repo files or descriptions. That belongs only in the sheet.
- `migration.sh` is **append only**: never edit earlier blocks. Use `CREATE TABLE IF NOT EXISTS`, never `CREATE OR REPLACE TABLE`.
- Label: `pipeline: <billing-product>` set in `schema.json` and by an `ALTER ... SET OPTIONS (labels=...)` block.

## How the migration block works (so you can debug it)
- `migration.sh` gets the helper `bq_sync_retry` once (copied from `templates/bq_sync_helper.sh`).
  It runs each statement on its own, sleeps 3 s after each (BigQuery allows about 5 metadata
  updates per table per 10 s) and retries rate limits with growing waits.
- Statements end with `;`. Column descriptions are one `ALTER TABLE ... ALTER COLUMN IF EXISTS c SET OPTIONS (description="...")`
  per 40 columns; **views** need one `ALTER VIEW` per column.
- The heredoc is unquoted, so inside the SQL string `"`, `$`, backtick and backslash are escaped,
  and a line break is written as `\\n` (heredoc turns it into `\n`, BigQuery into a newline).
  `schema.json` holds the real newline (`\n` in JSON). `check` proves the two give the same text.

## Gotchas learned on BILLE
- The BigQuery console, Knowledge Catalog and Google Sheets show line breaks as spaces. Check with `bq show --format=json`, or `verify`.
- Files are mostly CRLF, a few LF. The tool keeps each file's endings. Never rewrite whole files with a JSON dumper (it reformats them).
- Columns can exist live and not in the repo (or the reverse): `extract` prints them. Add missing columns to the sheet, drop stale ones, before applying.
- Descriptions cut off mid-word in Collibra (e.g. ending "a numb.") need a rewrite or a TDS answer.
- Some `schema.json` use 4-space indentation, some 2. The tool handles both.
- Pipeline label differs per product; ask TDS before changing a label.
- Never commit or push on someone's behalf unless asked.
