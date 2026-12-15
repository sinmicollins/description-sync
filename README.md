# Description sync (KT)

This folder lives outside the DH1 repo. The only things that ever change in the repo are the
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
5. Results are written to `work\<team>\<product>\` (`<product>_extract.json`, flags.json, sources.json, `<product>_sheet.tsv`, `<product>_format.gs`).
   Nothing in the repo changes until step 6 (`apply`).

To start a new product, copy `templates/product_template.json` to `products/c360/<name>.json`, fill it in, and run `python sync.py validate --product <name>` (see Step 0).

## Needs
Python 3.9+, `git`, the `bq` CLI (`gcloud auth login` first), the repo cloned next to this folder
(`..\cio-datahub-dsc-etl`; change `repo_path` in `products/<team>/<product>.json` if it is elsewhere).
Everything is run by hand with the scripts and Google Sheets. An AI model (Claude, Gemini or similar) is optional and only used for rows that have no description anywhere (see below).

## Steps (run from this folder)

| # | Command | What it does | Who decides |
|---|---|---|---|
| 0 | create `products/c360/p3bill.json` by hand, then `python sync.py validate --product p3bill` | Copy `templates/product_template.json`, fill in the label, tables and branch (`products/c360/p3bill.json` is a filled-in example). `validate` only checks the file and writes nothing. | You |
| 1 | `python sync.py extract --product p3bill` | Reads dv, qa and pr from BigQuery (description, labels, columns), the repo `schema.json`, and every Collibra / AI / BigQuery / Knowledge Catalog description with its score. Prints tables whose live columns differ from the repo. Writes `work/c360/p3bill/p3bill_extract.json`. | script |
| 2 | `python sync.py flag --product p3bill` | Flags blank, placeholder ("X column from source Y", "Unable to generate"), very short, cut-off and abbreviation-mismatch descriptions, and notes a stronger source description. Also lists every abbreviation in the names, with the meaning the shared table gives, in `abbrs.json` for the sheet. Writes `work/c360/p3bill/flags.json`. | script |
| 2b | `python sync.py sources --product p3bill` | Finds what feeds each table for the "This table is sourced from ..." sentence: the DAG that loads it names a work view, and the work view descriptions in the repo (`schemas/project_work`) are followed down to the `staging_*` tables. Writes `work/c360/p3bill/sources.json`; the sheet step adds the sentence from it. Tables it cannot trace are listed as UNRESOLVED. | script |
| 3 | optional: your own overrides | Nothing is required here. `sheet` (step 4) already picks the best source (score 70 or more) for every flagged column and leaves the rest as "needs a new description". If you want to override a choice before the sheet is built, save it in `work/c360/p3bill/decisions.json` as `{"dataset.table.column": {"text": "...", "source": "collibra", "score": 100, "note": "..."}}`; the table description key is `dataset.table.(table)`. You can also just fix the row in the sheet. | You |
| 4 | `python sync.py sheet --product p3bill` | Writes `work/c360/p3bill/p3bill_sheet.tsv` in the BILLE tab layout, and `p3bill_format.gs`, a small script that sets the colours, dropdowns, filter and widths. Paste the TSV into A1 of a new tab, then run the script (below) and send to TDS. | script, then you |
| 5 | TDS review | They answer in the TDS response / Comments columns. Fix the sheet. Download the tab as TSV. | TDS |
| 5b | `python sync.py format --product p3bill --sheet "<tab URL>"` (optional) | Previews the formatting; `apply` formats anyway. Formats every **Proposed value** the way it will be applied (prefix, line breaks, "sourced from" layout) and writes only that column to `work/c360/p3bill/p3bill_proposed_values.tsv`. Paste it back over the Proposed value column so the sheet shows the exact final text. | script, then you |
| 5c | `python sync.py abbrs --product p3bill --input reviewed.tsv --accept-listed` | Reads the meanings TDS wrote in the **Abbreviation meanings (TDS)** column and saves them as confirmed in `abbr_overrides` of the product file; `--accept-listed` also confirms the listed ones with one clear meaning. Run `flag` and `sheet` again afterwards. | script |
| 6 | `python sync.py apply --product p3bill --sheet "<tab URL>"` | Reads the Proposed values straight from the sheet tab (or `--input file.tsv`), formats them, updates `schema.json` and appends one block per table to `migration.sh`. Use `--dry-run` first. You must already be on branch `feat-p3bill-metadata-descriptions` (create it from master yourself, see Step 6). Refuses text that breaks the rules below. | script |
| 7 | `python sync.py check --product p3bill` | Decodes every migration block as BigQuery would see it and compares it to `schema.json`; checks the rules, label, line endings and `bash -n`. Must say "no problems". | script |
| 8 | you: `git diff`, commit, `gcloud builds submit` (build, deploys to dv), push, open PR (see Step 8) | | You |
| 9 | `python sync.py verify --product p3bill` | After deploy: reads the raw live text in dv, qa and pr and compares to the repo. | script |
| 10 | `python sync.py metadata --product p3bill --sheet "<tab URL>"` | Optional: writes the metadata TSV (proposed values, one row per table and column) to paste into the data product sheet. | script |

### Folders by team
Everything is grouped by team, then by data product: `products\<team>\<product>.json` and `work\<team>\<product>\`. Only the c360 team is set up (`products\c360\`, `work\c360\`). The team defaults to `c360`; for another team (for example b360) create `products\b360\` and add `--team b360` to every command. The file also holds `"team"`, which `validate` checks against the folder.

## Run it step by step (what to run, what it does, what you should see)
Run every command from this folder, one at a time, and read the output before the next one.
Replace `p3bill` with your product name.

### Before you start: `gcloud auth login`
- **What it does:** logs you in so `bq` can read BigQuery.
- **You should see:** a browser sign-in, then "You are now logged in".
- **If it goes wrong:** later steps say "Reauthentication failed". Run it again.

### Step 0: create `products/c360/<name>.json` by hand, then `python sync.py validate --product <name>`
- **Create the file (new product only).** Copy `templates\product_template.json` to `products\c360\<name>.json` (for example `products\c360\kb.json`). `products\c360\p3bill.json` is a filled-in example. Fill in:
  - `team`: the team folder it lives in (`c360`).
  - `product`: the short name, the same as in `--product` (for example `kb`).
  - `pipeline_label`: for example `billing-kb`.
  - `tables`: every table as `dataset.table`. A product can span several datasets, so write the dataset on each line.
  - `branch`: for example `feat-kb-metadata-descriptions`.
  - `abbr_overrides`: the abbreviations in your table and column names whose shared-table meaning is wrong or depends on context. Per token: `table` and `column` (the words the text should use at that level; any one of them is enough), and `avoid` (wrong expansions). Example of a saved entry: `"sec": {"table": ["section"], "column": ["second", "section"], "avoid": ["security", "secondary"]}`. The shared abbreviation table (`bq_abbr_list`) is not trusted for these. Start with an empty list (`{}`): nothing is assumed. TDS confirms the real meanings on the sheet and `abbrs --input` saves them here (entries saved that way have `"confirmed": true`).
  - `abbr_ignore`: words that are not abbreviations but still show on the sheet (for example `["type", "saving"]`). Start with `[]`. The script already leaves out ordinary words: words the descriptions use, words the shared table spells out in full (type, create, item), and a word the table only maps to itself.
  - Leave the other settings alone unless something moved (`repo_path` is where the repo is, relative to this folder).
- **What `validate` does:** only checks the file. It writes nothing. It makes sure no placeholders (`<...>`) are left, the product name and label look right, each table is `dataset.table` with no repeats, the repo is where `repo_path` says and every table has a `schema.json` in it.
- **You should see:** "OK: ... has N tables, label ..., branch ...", with the next command.
- **If it goes wrong:** each problem is printed as "PROBLEM: ...", for example a placeholder left in, a table without a dataset, or "no schema.json in the repo for ..." (wrong table name or dataset). Fix the file and run `validate` again.

### Step 1: `python sync.py extract --product <name>`
- **What it does:** reads dv, qa and pr in BigQuery, the repo `schema.json` files and every Collibra, AI, BigQuery and Knowledge Catalog description with its score.
- **You should see (about a minute):** "Wrote work\c360\<name>\<name>_extract.json" and "tables N, with source rows: ...". Any "PROBLEM:" lines list tables whose live columns differ from the repo.
- **If it goes wrong:** "Reauthentication failed" means log in again. A missing table means a wrong name in the config.

### Step 2: `python sync.py flag --product <name>`
- **What it does:** marks descriptions that are blank, placeholder text, too short, cut off or wrong for an abbreviation, and notes when a stronger source exists.
- **You should see:** "Wrote work\c360\<name>\flags.json" and "X of Y descriptions flagged". Hundreds flagged is normal for a new product.

- **Abbreviations:** the same step prints "N abbreviations listed on the sheet for TDS to confirm (X with one clear meaning, Y unclear)" and writes them to `abbrs.json`. They appear in the sheet, not in a separate file (see Step 4).

### Step 2b: `python sync.py sources --product <name>`
- **What it does:** finds the staging tables that feed each table (via the DAG and work views) for the "This table is sourced from ..." sentence.
- **You should see:** one line per table with its number of sources, then "Wrote work\c360\<name>\sources.json". A table that could not be traced shows UNRESOLVED; write its source sentence by hand in the sheet.

### Step 3 (optional): `work\c360\<name>\decisions.json`
- **What it does:** lets you override a choice before the sheet is built. Nothing is required.

### Step 4: `python sync.py sheet --product <name>`
- **What it does:** builds the sheet file in the BILLE layout (table row, label row and column rows with the current text, proposed text, source, score, origin and status) and `<name>_format.gs`, which formats the tab.
- **Abbreviations on the sheet:** nothing is assumed about what an abbreviation means. The column **Abbreviations to confirm** lists, on each table row, every abbreviation in the table's name and its columns, and on each column row the ones in that column's name, each with the meaning the shared table gives: `cust = customer`, `sec = second`, `min = minimum / minute`, or `ptt = ?` when the shared table has none. Ordinary words (billing, data, plan) are left out. TDS checks them. Where the proposal is right it needs no change. Where it is wrong or missing, TDS writes the right meaning in **Abbreviation meanings (TDS)**, normally on the table row, one per line: `sec = section`, `sec (column) = second / section` (a level in brackets limits it to tables or columns, `/` separates alternatives), `sec != security, secondary` (words to avoid). A row whose own name has an abbreviation that is still open (several meanings or `?`) is `TDS to confirm` (yellow) with "Abbreviation not confirmed yet: ..." in the Note, whatever the source, because its description may rest on a wrong meaning. Abbreviations with one clear meaning do not colour a row. Once TDS answers and you run the 5c step and `sheet` again, those rows lose the colour.
- **After TDS answers:** export the tab as TSV and run `python sync.py abbrs --product <name> --input reviewed.tsv --accept-listed`. It saves what TDS wrote, and with `--accept-listed` it also confirms every listed abbreviation that has one clear meaning and no answer from TDS (use that flag only once TDS has signed off the list). Abbreviations with several meanings or `?` stay open until TDS answers them. Then run `flag` and `sheet` again: confirmed abbreviations leave the list, and the descriptions are checked and chosen with the confirmed meanings.
- **Abbreviation check:** `sheet` checks the proposed text of every table and column against `abbr_overrides`. If the best source description uses a wrong expansion (for example `sec` read as "security"), it takes another source's description when that one is clean. If none is clean, it keeps the best one, sets Status to `TDS to confirm` and writes "Check the abbreviations: ..." in the Note. Fix those rows in the sheet and set the origin to `Written by team`.
- **You should see:** "Wrote work\c360\<name>\<name>_sheet.tsv (N rows incl header)", "Wrote ...<name>_format.gs", then the next steps.
- **Then you:**
  1. Make a new empty tab, click cell **A1**, and paste the TSV (open it in Notepad, select all, copy). Paste at A1: pasting anywhere else shifts every column.
  2. In the sheet open Extensions, Apps Script, paste the whole `<name>_format.gs` file, save, choose `formatSheet` and click Run. The first run asks you to allow it. It checks row 1 matches the header and stops with a message if not.
  3. Write the "needs a new description" rows (see Writing new descriptions), then send to TDS.

### Step 5: TDS review
- **What it does:** TDS answers in the TDS response and Comments columns, writes abbreviation meanings in **Abbreviation meanings (TDS)**, and changes Status to `Confirmed` as rows are agreed. You fix the sheet, then download the tab as TSV (File, Download, Tab-separated values).
- **Suggested order:** do the abbreviations first. Send the sheet, get the abbreviation meanings back, run step 5c, then `flag` and `sheet` again (the descriptions are chosen and checked with the confirmed meanings, and most yellow rows from open abbreviations go away). Paste the new sheet, then ask TDS to review the descriptions.

### Step 5b (optional): `python sync.py format --product <name> --sheet "<tab URL>"`
- **Why:** `apply` now formats every Proposed value itself, so this step is no longer required. Use it when you want the sheet to show the exact final text before applying: paste its output back over the Proposed value column. It matters most after TDS edits and for text you or a model wrote by hand.
- **What it does:** takes the reviewed tab exported as TSV and formats each Proposed value: starts it with "This table/view/column contains" ("This table holds x" becomes "This table contains x"), puts each item of a numbered list (1, 2, 3 or 1. 2. 3.) and each `EXAMPLES:`, `COMMENTS:`, `ARCHITECTURE CONSIDERATIONS:` or `BUSINESS RELATED INFORMATION:` section on its own line, puts "This table is sourced from ..." on its own line after a blank line, and removes stray spaces. Running it twice changes nothing. It does not change the meaning or the wording, so a terse description is fixed in the sheet itself (see Writing new descriptions), not here.
- **You should see:** up to eight before and after examples, then "N of M proposed values changed by formatting" and "Wrote work\c360\<name>\<name>_proposed_values.tsv". When N is 0, "Nothing to paste back".
- **Then you:** open the file in Notepad, select all, copy, click the **Proposed value header cell (row 1)** of the tab and paste. Look at the changed rows, then export the tab as TSV again for `apply`. Line breaks show as spaces in the sheet, so click a cell and look at the formula bar to see them.
- **If it goes wrong:** if the input has no Dataset, Table, Column or Proposed value columns it stops and says so.

### Step 6: `python sync.py apply --product <name> --sheet "<tab URL>" --dry-run`, then the same without `--dry-run`
- **Branch first:** in the dsc-etl repo run `git switch master`, `git pull`, `git switch -c <branch from the product file>`. `apply` stops with "On branch X, not Y" otherwise. Do not use `--new-branch` while on another product's branch: it would branch from there and the PR would carry that product's commits.
- **What it does:** reads the tab from Google Sheets (`--sheet`) or a TSV (`--input`), formats every Proposed value (prefix, line breaks, "sourced from" layout; it prints how many it changed), edits `schema.json` and appends one block per table to `migration.sh`. `--dry-run` shows what would change and touches nothing.
- **You should see:** one line per table ("label ..., table description ..., N column descriptions") and "Nothing was staged or committed. Next: python sync.py check ...". If a description breaks the rules you get "NOT APPLIED. Fix these in the sheet:" with a list. Fix the sheet and run again; nothing is changed until the whole list is clean.

**Reading the sheet directly (no export):** `abbrs`, `format` and `apply` accept `--sheet "<URL of the tab>"` instead of `--input`. Open the tab and copy the address bar (it has `gid=...`; a tab you delete and recreate gets a new gid, so copy the URL again), and run for example `python sync.py apply --product <name> --sheet "<url>" --dry-run`. It downloads the tab to `work\c360\<name>\<name>_from_sheet.tsv` first, so you always apply what is in the sheet right now. One-time setup: `gcloud auth login --enable-gdrive-access`, and your account must be able to open the sheet. If your organization blocks that, download the tab as TSV and use `--input`.

### Step 7: `python sync.py check --product <name>`
- **What it does:** decodes every migration block the way BigQuery would, and compares it to `schema.json`. It also checks the text rules, the label, line endings and shell syntax.
- **You should see:** "check finished, no problems". Any MISMATCH, BLANK, RULE, LABEL, MIXED or SYNTAX line is a real problem to fix before committing.

### Step 8: you commit, build, push and open the PR
- **What it does:** nothing from the script. The steps below are from the dsc-etl README ("Build and Deploy"). Run them in the dsc-etl repo, on your product branch.
1. Review `git diff`, then `git add` the changed `schema.json` and `migration.sh` files and commit. The build only includes changes between your `HEAD` and `origin/master`, so the commit must exist first.
2. Build, which also deploys to dv straight away (pick a short tag, for example `p3bill-descriptions`):

```powershell
gcloud builds submit . --substitutions=_CUSTOM_TAG=p3bill-descriptions --config=cloudbuild/build.yaml --project=cio-datahub-builder-dv-553d9b
```

3. Watch it in the console: https://console.cloud.google.com/cloud-build/builds?project=cio-datahub-builder-dv-553d9b . It must finish successfully.
4. `git push` the branch and open the PR. The PR's `HEAD` must match the commit you built, so do not commit anything else after the build. If you do, build again. The PR deploys the same artifact to qa. Merging to master releases it to pr.
- **If the PR build says "No URLs matched: gs://datahub-release-candidate-...<sha>.zip":** the dv build did not run, failed, or was built from a different commit than the PR's latest. Check `git rev-parse HEAD`, push, and build again.
- **Then:** run Step 9 (`verify`) once the changes are deployed.

### Step 9: `python sync.py verify --product <name>`
- **What it does:** after deploy, reads the raw live text in dv, qa and pr and compares it to the repo.
- **You should see:** "verify finished, live matches the repo in dv, qa and pr". Differences mean it is not deployed yet or something did not run. The console and Sheets show line breaks as spaces, but this check reads the real text.

### Step 10 (optional): `python sync.py metadata --product <name> --sheet "<tab URL>"`
- **What it does:** writes `work\c360\<name>\<name>_metadata.tsv` and `<name>_metadata_format.gs`, in the layout of the Metadata tab of the data product sheet: `Dataset, Table, Object Type, Level, Column, Data Type, Mode, Label, Description`. Each table has one `TABLE` row (Object Type `VIEW` for views, Label `pipeline: <label>`, the table description) followed by one `COLUMN` row per column (type and mode from `schema.json`).
- **Which descriptions:** with `--sheet` (or `--input file.tsv`) it uses the **Proposed values** from the sheet, formatted as `apply` formats them, so it works before or after `apply`. Without either it reads the descriptions from the repo's `schema.json` files, which hold the proposed text only after `apply` has run. It prints which one it used ("Descriptions from: ...").
- **You should see:** "Wrote ...\<name>_metadata.tsv (N rows incl header, M tables)". Open it in Notepad, copy, paste at cell A1 of a new tab, then run `formatMetadata` from the `.gs` file (Extensions > Apps Script) for the header colour, filter and blue table rows.

### Sheet formatting (step 4)
The script gives the header dark blue and bold, table rows light blue, and wraps text, freezes the header and turns the filter on. Two columns
decide the colours and what TDS sees:

| Column | Values | What it is for |
|---|---|---|
| **Proposed value origin** (J) | BigQuery (existing), Collibra (existing), AI generated (legacy job), AI generated (Knowledge Catalog), Written by team, AI generated (new draft) | Where the proposed text came from: one of our existing sources, text an AI model created, or text a person wrote. The script fills it; for a "needs a new description" row, pick it when you write the text. |
| **Status** (K) | `TDS to confirm`, `Confirmed` | Dropdown. The script sets `TDS to confirm` for everything that was formed or written (AI generated text and text written by the team; the "sourced from" sentence alone does not need confirming, it is only explained in the Note) and leaves rows copied from Collibra or BigQuery blank, unless the row's own name has an abbreviation that is still open (then it is `TDS to confirm` too). When TDS agrees, change it to `Confirmed`. |

Colours follow Status: **yellow** = `TDS to confirm`, **green** = `Confirmed`, no colour = no review needed.
The `.gs` script made by `sheet` sets all of this (header, wrap, freeze, filter, widths, the two colours,
the table and label row colours and both dropdowns), so there is nothing to set up by hand. The Note
column is free text only (for example why a description was rewritten); do not use it for status.

### Writing new descriptions (rows marked "needs a new description")
These columns (and tables) have no usable description in BigQuery, Collibra, the AI table or Knowledge
Catalog, so a person must write one. You can write it yourself, or paste the sheet into an AI model
(Claude is recommended; Gemini or another model also works) and ask it to draft the missing ones. Do not paste anything
you are not allowed to share with that tool. Whoever drafts it, give it this context, because a column
name alone is not enough:
1. The table: its name, dataset, current description and the pipeline label.
2. The sibling columns of the same table with their descriptions (shows what the table is about).
3. The "is sourced from" tables (`work/c360/<product>/sources.json`) and the DAG or work view that loads it.
4. The confirmed abbreviation meanings (`abbr_overrides` in the product file). The shared list (`bq_abbr_list`) has wrong entries (for example `rm`, `pi`, `sec`, `mb`), so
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
set "Proposed value origin" to `Written by team` or `AI generated (new draft)`, set Status to `TDS to confirm` and put the basis in the Note. A draft is a proposal: TDS confirms it like any other formed description.

## Rules for the text (apply enforces them)
- Table: starts `This table contains ...`; view: `This view contains ...`; column: `This column contains ...`.
- `This table is sourced from <staging table>.` goes on its own line with a blank line before it.
- Line breaks go before each item of a numbered list, before `EXAMPLES:`, `COMMENTS:` and similar sections. `sheet` and `format` add them for you.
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
