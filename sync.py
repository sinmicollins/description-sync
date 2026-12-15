#!/usr/bin/env python3
"""Description sync for one data product (tables, views, columns, pipeline label).

This tool lives OUTSIDE the cio-datahub-dsc-etl repo. It only ever changes the schema.json and
migration.sh files of the tables in the product's config, in a new branch of that repo.
It never commits or pushes.

Usage (needs Python 3.9+, the bq CLI logged in, and git):

    python sync.py validate --product p3bill
    python sync.py extract --product p3bill
    python sync.py flag    --product p3bill
    python sync.py sources --product p3bill
    python sync.py sheet   --product p3bill
    python sync.py apply   --product p3bill --input final.tsv
    python sync.py check   --product p3bill
    python sync.py verify  --product p3bill

See README.md for what each step does and what a person must decide in between.
Standard library only.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.join(os.path.dirname(HERE), "cio-datahub-dsc-etl")
BS = chr(92)
NL = chr(10)
ENVS = {
    "dv": "cio-datahub-enterprise-dv-e8ff",
    "qa": "cio-datahub-enterprise-qa-ecf3",
    "pr": "cio-datahub-enterprise-pr-183a",
}
SHEET_HEADER = ["Dataset", "Table", "Column", "Change type", "Winning source", "Current score",
                "Proposed score", "Current value", "Proposed value", "Proposed value origin", "Status",
                "BigQuery label", "Repo label (schema.json)", "Note", "TDS response", "Comments"]
STATUS_TODO, STATUS_DONE = "TDS to confirm", "Confirmed"
ORIGINS = ["BigQuery (existing)", "Collibra (existing)", "AI generated (legacy job)",
           "AI generated (Knowledge Catalog)", "Written by team", "AI generated (new draft)"]
ORIGIN_OF = {"bigquery": ORIGINS[0], "collibra": ORIGINS[1], "ai": ORIGINS[2], "knowledge catalog": ORIGINS[3]}


def origin_of(source):
    return ORIGIN_OF.get((source or "").strip().lower(), "")


def status_for(origin):
    """AI generated text is always confirmed by TDS; so is anything we wrote."""
    return STATUS_TODO if (origin.startswith("AI generated") or origin == "Written by team") else ""
PLACEHOLDER = re.compile(r"(column|field|table)\s+(of|from)\s+(the\s+)?(source\s+)?(table|column|[A-Za-z_]+\.[A-Za-z_]+)|^unable to generate|^produce\b|^create\b", re.I)
TOKEN_STOP = {"id", "cd", "nm", "ts", "dt", "num", "txt"}  # too generic to judge as abbreviations


# ----------------------------------------------------------------------------- helpers
TEAM = "c360"  # set from --team in main(); the folder under products/ and work/


def cfg_path(product):
    return os.path.join(HERE, "products", TEAM, product + ".json")


def work_dir(product):
    p = os.path.join(HERE, "work", TEAM, product)
    os.makedirs(p, exist_ok=True)
    return p


def load_cfg(product):
    p = cfg_path(product)
    if not os.path.exists(p):
        sys.exit("No config %s. Copy templates/product_template.json to it and fill it in." % p)
    cfg = json.load(open(p, encoding="utf-8"))
    cfg.setdefault("repo_path", os.path.join("..", "cio-datahub-dsc-etl"))
    cfg["repo_path"] = os.path.abspath(os.path.join(HERE, cfg["repo_path"]))  # relative paths are from this folder
    if not os.path.isdir(os.path.join(cfg["repo_path"], ".git")):
        sys.exit("repo_path %s is not a git repo; fix it in %s" % (cfg["repo_path"], p))
    return cfg


def schema_path(cfg, dataset, table):
    return os.path.join(cfg["repo_path"], cfg["repo_schemas_root"], dataset, table, "schema.json")


def tables_of(cfg):
    """[(dataset, table)] from 'dataset.table' strings."""
    return [tuple(t.split(".")) for t in cfg["tables"]]


def is_view(table):
    return table.endswith("_view")


def run(args, input_text=None):
    r = subprocess.run(args, capture_output=True, text=True, input=input_text,
                       shell=(os.name == "nt"), encoding="utf-8", errors="replace")
    return r.returncode, r.stdout, r.stderr


def bq_show(project, dataset, table):
    rc, out, err = run(["bq", "show", "--format=json", "%s:%s.%s" % (project, dataset, table)])
    return None if rc else json.loads(out)


def bq_query(project, sql):
    rc, out, err = run(["bq", "query", "--project_id=" + project, "--use_legacy_sql=false",
                        "--format=json", "--max_rows=100000", sql])
    if rc:
        return None, err.strip()[:300]
    try:
        return json.loads(out or "[]"), ""
    except ValueError:
        return None, out[:300]


def esc_json(s):
    return json.dumps(s, ensure_ascii=True)[1:-1]


def esc_sql(s):
    """Text inside a double quoted SQL string in an UNQUOTED bash heredoc.
    A real newline becomes backslash-backslash-n: the heredoc turns it into backslash-n,
    BigQuery turns that into a newline."""
    for a in (BS, "$", "`", '"'):
        s = s.replace(a, BS + a)
    return s.replace(NL, BS + BS + "n")


def cell(v):
    v = "" if v is None else str(v)
    if any(c in v for c in '\t\n\r"'):
        v = '"' + v.replace('"', '""') + '"'
    return v


def with_prefix(text, kind):
    """kind: 'column', 'table' or 'view'. Adds 'This <kind> contains' when missing."""
    text = (text or "").strip()
    if not text:
        return text
    lead = "This %s contains" % kind
    if text.lower().startswith(lead.lower()):
        return lead + text[len(lead):]
    m = re.match(r"audit column:\s*(.+)$", text, re.I | re.S)
    if m:  # 'Audit column: Date and time ...' -> 'This column contains the date and time ...'
        rest = m.group(1).strip()
        return "%s the %s" % (lead, rest[0].lower() + rest[1:])
    first = text.split(" ", 1)[0]
    keep_case = first.isupper() or any(c.isdigit() or c == "_" for c in first)
    body = text if keep_case else text[0].lower() + text[1:]
    return "%s %s" % (lead, body)


def sourced_layout(text):
    """Put 'This table is sourced from ...' on its own line after a blank line."""
    m = re.search(r"\s*(This (?:table|view) is sourced from\b.*)$", text, re.S)
    if not m:
        return text
    head = text[:m.start()].rstrip()
    return (head + NL + NL + m.group(1).strip()) if head else m.group(1).strip()


# ----------------------------------------------------------------------------- validate
REQUIRED_KEYS = ("team", "product", "pipeline_label", "repo_path", "repo_schemas_root", "tables", "branch",
                 "descriptions_project", "ent_project", "abbr_table", "abbr_column", "abbr_word_column")


def cmd_validate(a):
    """Checks products/<product>.json (which you create by hand from templates/product_template.json).
    Writes nothing."""
    p = cfg_path(a.product)
    if not os.path.exists(p):
        sys.exit("No file %s. Copy templates/product_template.json to it and fill it in." % p)
    try:
        cfg = json.load(open(p, encoding="utf-8-sig"))
    except ValueError as e:
        sys.exit("%s is not valid JSON: %s" % (p, e))
    problems = []
    for k in REQUIRED_KEYS:
        v = cfg.get(k)
        if v in (None, "", []):
            problems.append("missing value for \"%s\"" % k)
        elif "<" in json.dumps(v):
            problems.append("\"%s\" still has a placeholder (<...>): fill it in" % k)
    if cfg.get("team") and cfg["team"] != TEAM:
        problems.append("\"team\" is %r but the file is in products/%s (use --team)" % (cfg["team"], TEAM))
    if cfg.get("product") and cfg["product"] != a.product:
        problems.append("\"product\" is %r but you ran --product %s" % (cfg["product"], a.product))
    if not str(cfg.get("pipeline_label", "")).startswith("billing-"):
        problems.append("\"pipeline_label\" should look like billing-<name>")
    tables = cfg.get("tables") or []
    if not isinstance(tables, list):
        problems.append("\"tables\" must be a list of dataset.table")
        tables = []
    bad = [t for t in tables if not isinstance(t, str) or t.count(".") != 1 or not all(t.split("."))]
    if bad:
        problems.append("each table must be written dataset.table, fix: %s" % ", ".join(map(str, bad)))
    dup = sorted({t for t in tables if tables.count(t) > 1})
    if dup:
        problems.append("listed twice: %s" % ", ".join(dup))
    repo = os.path.abspath(os.path.join(HERE, cfg.get("repo_path") or ""))
    if not os.path.isdir(os.path.join(repo, ".git")):
        problems.append("repo_path %s is not a git repo" % repo)
    else:
        for t in tables:
            if t not in bad and not os.path.exists(schema_path(dict(cfg, repo_path=repo), *t.split("."))):
                problems.append("no schema.json in the repo for %s (wrong name or dataset?)" % t)
    for pr in problems:
        print("PROBLEM:", pr)
    if problems:
        sys.exit("%d problem(s) in %s. Fix them and run validate again." % (len(problems), p))
    print("OK: %s has %d tables, label %s, branch %s. Next: python sync.py extract --product %s" % (
        p, len(tables), cfg["pipeline_label"], cfg["branch"], a.product))


# ----------------------------------------------------------------------------- extract
def cmd_extract(a):
    cfg = load_cfg(a.product)
    wd = work_dir(a.product)
    tabs = tables_of(cfg)
    jobs = [(e, ds, t) for (ds, t) in tabs for e in ENVS]
    with ThreadPoolExecutor(8) as ex:
        shown = dict(zip(jobs, ex.map(lambda j: bq_show(ENVS[j[0]], j[1], j[2]), jobs)))
    data = {}
    problems = []
    for ds, t in tabs:
        repo = json.load(open(schema_path(cfg, ds, t), encoding="utf-8"))
        item = {"dataset": ds, "table": t, "kind": "VIEW" if is_view(t) else "TABLE",
                "repo": {"description": repo.get("description", ""), "labels": repo.get("labels", {}),
                         "columns": [{"name": f["name"], "type": f["type"], "mode": f.get("mode", "NULLABLE"),
                                      "description": f.get("description", "")} for f in repo["schema"]["fields"]]},
                "live": {}}
        live_union = set()
        for e in ENVS:
            d = shown[(e, ds, t)]
            if d is None:
                item["live"][e] = None
                problems.append("%s.%s not found in %s" % (ds, t, e))
                continue
            cols = [{"name": f["name"], "type": f["type"], "description": f.get("description", "")}
                    for f in d.get("schema", {}).get("fields", [])]
            item["live"][e] = {"description": d.get("description", ""), "labels": d.get("labels", {}), "columns": cols}
            live_union |= {c["name"] for c in cols}
        repo_cols = {c["name"] for c in item["repo"]["columns"]}
        if live_union and live_union != repo_cols:
            problems.append("%s.%s columns differ: only live %s | only repo %s" % (
                ds, t, sorted(live_union - repo_cols), sorted(repo_cols - live_union)))
        data[ds + "." + t] = item
    # descriptions from Collibra / AI / BigQuery / Knowledge Catalog, with scores
    src = {"tables": {}, "columns": {}}
    names = ", ".join("'%s.%s'" % x for x in tabs)
    p = cfg["descriptions_project"]
    q_t = ("SELECT dataset_name, table_name, description_source, description, score "
           "FROM `%s.work_datahub_ui.bq_table_descriptions` WHERE current_ind='Y' AND project_name='%s' "
           "AND CONCAT(dataset_name,'.',table_name) IN (%s)") % (p, cfg["ent_project"], names)
    q_c = ("SELECT dataset_name, table_name, column_name, description_source, description, score "
           "FROM `%s.work_datahub_ui.bq_column_descriptions` WHERE current_ind='Y' AND project_name='%s' "
           "AND CONCAT(dataset_name,'.',table_name) IN (%s)") % (p, cfg["ent_project"], names)
    rows, err = bq_query(p, q_t)
    if rows is None:
        problems.append("could not read bq_table_descriptions: " + err)
    for r in rows or []:
        src["tables"].setdefault(r["dataset_name"] + "." + r["table_name"], []).append(
            {"source": r["description_source"], "score": _num(r.get("score")), "text": r["description"]})
    rows, err = bq_query(p, q_c)
    if rows is None:
        problems.append("could not read bq_column_descriptions: " + err)
    for r in rows or []:
        key = r["dataset_name"] + "." + r["table_name"] + "." + r["column_name"]
        src["columns"].setdefault(key, []).append(
            {"source": r["description_source"], "score": _num(r.get("score")), "text": r["description"]})
    json.dump({"tables": data, "sources": src}, open(os.path.join(wd, "%s_extract.json" % a.product), "w", encoding="utf-8"), indent=1)
    print("Wrote", os.path.join(wd, "%s_extract.json" % a.product))
    print("tables %d, with source rows: %d tables, %d columns" % (len(tabs), len(src["tables"]), len(src["columns"])))
    for pr_ in problems:
        print("PROBLEM:", pr_)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------- flag
def load_abbr(cfg):
    sql = "SELECT %s AS abbr, %s AS word FROM `%s`" % (cfg["abbr_column"], cfg["abbr_word_column"], cfg["abbr_table"])
    rows, err = bq_query(cfg["abbr_table"].split(".")[0], sql)
    if rows is None:
        print("WARNING: abbreviation table not readable, abbreviation check skipped:", err)
        return {}
    out = {}
    for r in rows:
        if r.get("abbr") and r.get("word"):
            out.setdefault(r["abbr"].strip().lower(), set()).add(r["word"].strip().lower())
    return out


def reasons_for(name, text, kind, abbr):
    r = []
    t = (text or "").strip()
    if not t:
        return ["blank"]
    if PLACEHOLDER.search(t):
        r.append("placeholder or generator failure text")
    if t.lower().replace("_", " ") == name.lower().replace("_", " "):
        r.append("only repeats the name")
    if len(t) < (25 if kind == "column" else 40):
        r.append("very short")
    if not re.search(r"[.!?)\]\"'\d]$", t):
        r.append("no ending punctuation (possibly cut off)")
    low = t.lower()
    if PLACEHOLDER.search(t) or len(t) < 40:
        return r  # already flagged; an abbreviation check on template text only adds noise
    for tok in name.lower().split("_"):
        if tok in abbr and tok not in TOKEN_STOP and len(tok) >= 3:
            words = abbr[tok] - {tok}
            if not words:
                continue
            if not any(w[:5] in low for w in words):
                r.append("abbreviation %s should read %s but the text does not say so" % (tok, "/".join(sorted(words))))
    return r


def best_candidate(cands):
    good = [x for x in cands if x["text"] and not PLACEHOLDER.search(x["text"])]
    return max(good, key=lambda x: x["score"] or 0, default=None)


def cmd_flag(a):
    cfg = load_cfg(a.product)
    wd = work_dir(a.product)
    ex = json.load(open(os.path.join(wd, "%s_extract.json" % a.product), encoding="utf-8"))
    abbr = load_abbr(cfg)
    flags = []
    for key, item in ex["tables"].items():
        kind_t = "view" if item["kind"] == "VIEW" else "table"
        cur_t = (item["live"].get("pr") or {}).get("description") or item["repo"]["description"]
        flags.append({"level": "TABLE", "dataset": item["dataset"], "table": item["table"], "column": "",
                      "current": cur_t, "reasons": reasons_for(item["table"], cur_t, kind_t, {}),
                      "candidates": ex["sources"]["tables"].get(key, [])})
        live_cols = {c["name"]: c["description"] for c in ((item["live"].get("pr") or {}).get("columns") or [])}
        for c in item["repo"]["columns"]:
            cur = live_cols.get(c["name"], c["description"])
            rs = reasons_for(c["name"], cur, "column", abbr)
            cands = ex["sources"]["columns"].get(key + "." + c["name"], [])
            best = best_candidate(cands)
            if rs and best and (best["score"] or 0) >= 70 and best["text"].strip() != (cur or "").strip():
                rs = rs + ["a stronger description exists (%s, score %s)" % (best["source"], best["score"])]
            flags.append({"level": "COLUMN", "dataset": item["dataset"], "table": item["table"], "column": c["name"],
                          "current": cur, "reasons": rs, "candidates": cands})
    json.dump(flags, open(os.path.join(wd, "flags.json"), "w", encoding="utf-8"), indent=1)
    n = [f for f in flags if f["reasons"]]
    print("Wrote", os.path.join(wd, "flags.json"))
    print("%d of %d descriptions flagged" % (len(n), len(flags)))
    print("NEXT: run the sources step (optional), then the sheet step. Flagged columns get the best source")
    print("description (score 70+); columns with none are marked 'needs a new description' for a person to write.")



# ----------------------------------------------------------------------------- sources
def _project_desc(root, ds, t):
    p = os.path.join(root, ds, t, "schema.json")
    if not os.path.exists(p):
        return None
    return json.load(open(p, encoding="utf-8")).get("description", "")


def _find_work_obj(root, ds, t):
    base = re.sub(r"_view$", "", t)
    b2 = base.replace("_work", "")
    for n in (t, "bq_" + t, base + "_view", "bq_" + base + "_view", b2 + "_view", "bq_" + b2 + "_view", b2, "bq_" + b2):
        if os.path.exists(os.path.join(root, ds, n, "schema.json")):
            return n
    return None


def _trace(root, ds, t, seen, out, unres):
    if ds.startswith("staging") or ds.startswith("ent_"):
        out.add("%s.%s" % (ds, t))
        return
    n = _find_work_obj(root, ds, t)
    if not n:
        unres.add("%s.%s" % (ds, t))
        return
    if (ds, n) in seen:
        return
    seen.add((ds, n))
    head = _project_desc(root, ds, n).split(" for ent_")[0]
    for a, b in re.findall(r"([a-z_0-9]+)\.([a-z_0-9]+)", head):
        _trace(root, a, b, seen, out, unres)


def cmd_sources(a):
    """Finds what feeds each table: the DAG that loads it names a work view, and the repo's work view
    descriptions ('View of staging_x.y ... for ent_a.b') are followed down to the staging tables."""
    cfg = load_cfg(a.product)
    wd = work_dir(a.product)
    root = os.path.join(cfg["repo_path"], "schemas", "project_work")
    dags = []
    for dp, _, fs in os.walk(os.path.join(cfg["repo_path"], "pipelines")):
        dags += [os.path.join(dp, f) for f in fs if f.endswith(".yaml") and "BQ_to_BQ" in f]
    txt = {d: open(d, encoding="utf-8", errors="ignore").read() for d in dags}
    res = {}
    for ds, t in tables_of(cfg):
        views = set()
        for d, x in txt.items():
            if re.search(r"int_table:\s*'?%s\.%s'?\s*$" % (ds, t), x, re.M):
                m = re.search(r"work_view:\s*'?([\w]+)\.([\w]+)", x)
                if m:
                    views.add((m.group(1), m.group(2)))
        out, unres = set(), set()
        for vds, vt in views:
            _trace(root, vds, vt, set(), out, unres)
        res[ds + "." + t] = {"views": sorted("%s.%s" % v for v in views), "sources": sorted(out), "unresolved": sorted(unres)}
        print("%s.%s: %d sources%s" % (ds, t, len(out), (" UNRESOLVED " + ", ".join(sorted(unres))) if unres else ""))
    json.dump(res, open(os.path.join(wd, "sources.json"), "w", encoding="utf-8"), indent=1)
    print("Wrote", os.path.join(wd, "sources.json"), "- the sheet step adds the 'is sourced from' sentence from it")


def sourced_sentence(kind, sources):
    names = sorted(sources)
    if not names:
        return ""
    lst = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return "This %s is sourced from %s." % (kind, lst)

# ----------------------------------------------------------------------------- sheet
def cmd_sheet(a):
    cfg = load_cfg(a.product)
    wd = work_dir(a.product)
    ex = json.load(open(os.path.join(wd, "%s_extract.json" % a.product), encoding="utf-8"))
    flags = json.load(open(os.path.join(wd, "flags.json"), encoding="utf-8"))
    dec_p = os.path.join(wd, "decisions.json")
    decisions = json.load(open(dec_p, encoding="utf-8")) if os.path.exists(dec_p) else {}
    fl = {(f["table"], f["column"]): f for f in flags}
    sp_ = os.path.join(wd, "sources.json")
    sources = json.load(open(sp_, encoding="utf-8")) if os.path.exists(sp_) else {}
    rows = [SHEET_HEADER]
    for key, item in ex["tables"].items():
        t = item["table"]
        kind_t = "view" if item["kind"] == "VIEW" else "table"
        live_pr = item["live"].get("pr") or {}
        cur_t = live_pr.get("description") or item["repo"]["description"]
        d = decisions.get(key + ".(table)", {})
        prop_t = d.get("text") or sourced_layout(with_prefix(cur_t, kind_t))
        srcs = sources.get(key, {}).get("sources", [])
        added_src = False
        if srcs and "is sourced from" not in prop_t:
            prop_t = prop_t.rstrip() + NL + NL + sourced_sentence(kind_t, srcs)
            added_src = True
        ctype = d.get("change_type") or ("No change" if prop_t == cur_t else "Format change")
        note = d.get("note", "")
        if added_src:
            ctype = ctype if ctype not in ("No change", "Format change") else "Layout change to table description"
            note = (note + " " if note else "") + (
                "The 'is sourced from' sentence lists the staging tables found by following the work views that load this table in cio-datahub-dsc-etl.")
        if d.get("text"):
            t_origin = origin_of(d.get("source")) or "Written by team"
        else:
            t_origin = ORIGINS[0]
        t_status = STATUS_TODO if (d.get("text") or added_src or status_for(t_origin)) else ""
        rows.append([item["dataset"], t, "(table description)", ctype, d.get("source", ""), "", "", cur_t, prop_t,
                     t_origin, t_status, "", "", note, "", ""])
        rows.append(["", "", "(pipeline label)", "Label change to " + cfg["pipeline_label"], "", "", "", "",
                     cfg["pipeline_label"], "", "", (live_pr.get("labels") or {}).get("pipeline", ""),
                     item["repo"]["labels"].get("pipeline", ""), "", "", ""])
        live_cols = {c["name"]: c["description"] for c in (live_pr.get("columns") or [])}
        for c in item["repo"]["columns"]:
            n = c["name"]
            cur = live_cols.get(n, c["description"])
            f = fl.get((t, n), {})
            d = decisions.get(key + "." + n, {})
            cands = f.get("candidates", [])
            cur_score = next((x["score"] for x in cands if (x["text"] or "").strip() == (cur or "").strip()), "")
            if d.get("text"):
                prop, src, score, ct = d["text"], d.get("source", ""), d.get("score", ""), d.get("change_type", "Rewritten")
                origin = origin_of(src) or "Written by team"
                status = STATUS_TODO
            elif f.get("reasons"):
                b = best_candidate(cands)
                if b and (b["score"] or 0) >= 70:
                    prop, src, score, ct = with_prefix(b["text"], "column"), b["source"], b["score"], "Weak in BigQuery"
                    origin = origin_of(src)
                    status = status_for(origin)
                else:
                    prop, src, score, ct = "", "", "", "Weak in BigQuery (needs a new description)"
                    origin, status = "", STATUS_TODO  # a person writes it (pick the origin when you do)
            else:
                prop, src, score = with_prefix(cur, "column"), "", ""
                ct = "No change" if prop == (cur or "").strip() else "Format change"
                origin, status = ORIGINS[0], ""
            rows.append(["", "", n, ct, src, cur_score, score, cur, prop, origin, status, "", "", d.get("note", ""), "", ""])
    out = os.path.join(wd, "%s_sheet.tsv" % a.product)
    with open(out, "w", encoding="utf-8", newline="") as fh:
        for r in rows:
            fh.write("\t".join(cell(c) for c in r) + "\r\n")
    print("Wrote", out, "(%d rows incl header)" % len(rows))
    print("Open it in Notepad, select all, copy, paste into cell A1 of a new tab, then format it (README step 4).")


# ----------------------------------------------------------------------------- apply
DESC_LINE = re.compile(r'^(\s*)"description":\s*"((?:[^"' + BS + BS + r']|' + BS + BS + r'.)*)"(,?)\s*$')
NAME_LINE = re.compile(r'^(\s*)"name":\s*"([^"]+)"')


def apply_schema(path, table_desc, label, cols):
    """Line based edit: keeps the file's formatting and line endings. cols = {name: text}."""
    raw = open(path, "rb").read().decode("utf-8")
    before = json.loads(raw)
    out = []
    in_fields = False
    obj = None
    done_top = done_label = False
    n = 0
    for line in raw.split(NL):
        cr = "\r" if line.endswith("\r") else ""
        body = line[:-1] if cr else line
        if not in_fields:
            if table_desc is not None and not done_top and re.match(r'^\s*"description":', body):
                m = DESC_LINE.match(body)
                out.append('%s"description": "%s"%s%s' % (m.group(1), esc_json(table_desc), m.group(3), cr))
                done_top = True
                continue
            if label and not done_label and re.match(r'^\s*"pipeline":', body):
                ind = re.match(r"^(\s*)", body).group(1)
                tail = "," if body.rstrip().endswith(",") else ""
                out.append('%s"pipeline": "%s"%s%s' % (ind, label, tail, cr))
                done_label = True
                continue
        if re.match(r'^\s*"fields":\s*\[', body):
            in_fields = True
            out.append(line)
            continue
        if in_fields:
            s = body.strip()
            if s == "{":
                obj = {"name": None, "desc": None, "indent": None}
                out.append(line)
                continue
            if obj is not None:
                m = NAME_LINE.match(body)
                if m and obj["name"] is None:
                    obj["name"], obj["indent"] = m.group(2), m.group(1)
                    out.append(line)
                    continue
                m = DESC_LINE.match(body)
                if m and obj["desc"] is None:
                    obj["desc"], obj["dm"], obj["dcr"] = len(out), m, cr
                    out.append(line)
                    continue
                if s.startswith("}"):
                    nm = obj["name"]
                    if nm in cols:
                        if obj["desc"] is not None:
                            m = obj["dm"]
                            out[obj["desc"]] = '%s"description": "%s"%s%s' % (m.group(1), esc_json(cols[nm]), m.group(3), obj["dcr"])
                        else:
                            last = out[-1]
                            lcr = "\r" if last.endswith("\r") else ""
                            lb = last[:-1] if lcr else last
                            if not lb.rstrip().endswith(","):
                                out[-1] = lb.rstrip() + "," + lcr
                            out.append('%s"description": "%s"%s' % (obj["indent"], esc_json(cols[nm]), lcr))
                        n += 1
                    obj = None
                    out.append(line)
                    continue
        out.append(line)
    new = NL.join(out)
    after = json.loads(new)
    assert n == len(cols), "columns not found in schema.json: %d of %d" % (n, len(cols))
    assert [f["name"] for f in before["schema"]["fields"]] == [f["name"] for f in after["schema"]["fields"]]
    for fb, fa in zip(before["schema"]["fields"], after["schema"]["fields"]):
        assert fb["type"] == fa["type"] and fb.get("mode") == fa.get("mode")
        assert fa.get("description") == cols.get(fa["name"], fb.get("description")), fa["name"]
    if table_desc is not None:
        assert after["description"] == table_desc
    if label:
        assert after["labels"]["pipeline"] == label
    return new


def sync_block(date, product, kind, label, table_desc, cols, order):
    """The appended migration.sh block. Statements end with ';', one metadata update each."""
    K = "VIEW" if kind == "VIEW" else "TABLE"
    L = ["", "# description-sync %s %s: pipeline label, table and column descriptions" % (date, product),
         "bq_sync_retry << EOQ"]
    if label:
        L += ["ALTER %s $dataset.$table" % K, 'SET OPTIONS (labels=[("pipeline", "%s")]);' % label, ""]
    if table_desc is not None:
        L += ["ALTER %s $dataset.$table" % K, 'SET OPTIONS (description="%s");' % esc_sql(table_desc)]
    names = [n for n in order if n in cols]
    if K == "TABLE":
        for i in range(0, len(names), 40):  # one ALTER per 40 columns keeps statements small
            chunk = names[i:i + 40]
            L += ["", "ALTER TABLE $dataset.$table"]
            for j, n in enumerate(chunk):
                end = ";" if j == len(chunk) - 1 else ","
                L.append('ALTER COLUMN IF EXISTS %s SET OPTIONS (description="%s")%s' % (n, esc_sql(cols[n]), end))
    else:
        for n in names:
            L += ["", "ALTER VIEW $dataset.$table",
                  'ALTER COLUMN IF EXISTS %s SET OPTIONS (description="%s");' % (n, esc_sql(cols[n]))]
    L.append("EOQ")
    return L


def read_final(path):
    import csv
    csv.field_size_limit(10 ** 8)
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh, delimiter="\t"))
    hdr = rows[0]
    ix = {h: hdr.index(h) for h in ("Dataset", "Table", "Column", "Proposed value")}
    res = {}
    ds = tb = None
    for r in rows[1:]:
        r = r + [""] * (len(hdr) - len(r))
        ds = r[ix["Dataset"]] or ds
        tb = r[ix["Table"]] or tb
        if r[ix["Column"]]:
            res[(ds, tb, r[ix["Column"]])] = r[ix["Proposed value"]]
    return res


def validate_text(kind, text, where):
    errs = []
    lead = "This %s contains" % kind
    if not text.startswith(lead):
        errs.append("%s: must start with '%s'" % (where, lead))
    if re.search(r"needs? (tds )?(review|confirm)", text, re.I):
        errs.append("%s: review wording inside a description" % where)
    if kind in ("table", "view") and "is sourced from" in text:
        if (NL + NL + "This %s is sourced from" % kind) not in text:
            errs.append("%s: the 'is sourced from' sentence must be on its own line after a blank line" % where)
    if "\r" in text or re.search(r"[ \t]\n|\n[ \t]|\n\n\n", text) or text != text.strip():
        errs.append("%s: stray whitespace around a line break" % where)
    return errs


def cmd_apply(a):
    cfg = load_cfg(a.product)
    repo_path = cfg["repo_path"]
    final = read_final(a.input)
    rc, cur, _ = run(["git", "-C", repo_path, "rev-parse", "--abbrev-ref", "HEAD"])
    cur = cur.strip()
    if cur != cfg["branch"] and not a.dry_run:
        if cur in ("master", "main") or a.new_branch:
            rc, o, e = run(["git", "-C", repo_path, "checkout", "-b", cfg["branch"]])
            if rc:
                sys.exit("could not create branch %s: %s" % (cfg["branch"], e))
            print("Created branch", cfg["branch"])
        else:
            sys.exit("On branch %s, not %s. Switch, or pass --new-branch to branch from here." % (cur, cfg["branch"]))
    date = datetime.date.today().isoformat()
    helper = open(os.path.join(HERE, "templates", "bq_sync_helper.sh"), encoding="utf-8").read()
    plan, errors = [], []
    for ds, t in tables_of(cfg):
        sp = schema_path(cfg, ds, t)
        repo = json.load(open(sp, encoding="utf-8"))
        kind = "VIEW" if is_view(t) else "TABLE"
        kw = kind.lower()
        td = final.get((ds, t, "(table description)"), "").strip()
        label = final.get((ds, t, "(pipeline label)"), "").strip() or cfg["pipeline_label"]
        td_new = td if td and td != repo.get("description") else None
        if td_new:
            errors += validate_text(kw, td_new, "%s.%s table" % (ds, t))
        repo_cols = {f["name"]: f.get("description", "") for f in repo["schema"]["fields"]}
        cols = {}
        for (d2, t2, c), txt in final.items():
            if (d2, t2) != (ds, t) or c.startswith("("):
                continue
            txt = txt.strip()
            if c not in repo_cols:
                errors.append("%s.%s.%s: in the sheet but not in schema.json" % (ds, t, c))
            elif not txt:
                errors.append("%s.%s.%s: Proposed value is empty" % (ds, t, c))
            elif txt != repo_cols[c]:
                errors += validate_text("column", txt, "%s.%s.%s" % (ds, t, c))
                cols[c] = txt
        label_new = label if label != repo.get("labels", {}).get("pipeline") else None
        plan.append((ds, t, kind, sp, td_new, label_new, cols, [f["name"] for f in repo["schema"]["fields"]]))
    if errors:
        print("NOT APPLIED. Fix these in the sheet and export again:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    for ds, t, kind, sp, td_new, label_new, cols, order in plan:
        if td_new is None and label_new is None and not cols:
            print("no change", t)
            continue
        mp = os.path.join(os.path.dirname(sp), "migration.sh")
        raw = open(mp, "rb").read().decode("utf-8")
        if ("# description-sync %s %s:" % (date, a.product)) in raw and not a.force:
            sys.exit("%s already has a block from today; use --force to add another" % mp)
        new_schema = apply_schema(sp, td_new, label_new, cols)
        nl = "\r\n" if "\r\n" in raw else NL
        add = []
        if "bq_sync_retry()" not in raw:
            add += [""] + helper.rstrip(NL).split(NL)
        add += sync_block(date, a.product, kind, label_new, td_new, cols, order)
        if not a.dry_run:
            open(sp, "wb").write(new_schema.encode("utf-8"))
            open(mp, "wb").write((raw.rstrip("\r\n") + nl + nl.join(add) + nl).encode("utf-8"))
        print("%s %s: label %s, table description %s, %d column descriptions" % (
            "would update" if a.dry_run else "updated", t, bool(label_new), bool(td_new), len(cols)))
    print("Nothing was staged or committed. Next: python sync.py check --product %s" % a.product)


# ----------------------------------------------------------------------------- check (repo self consistency)
def decode_blocks(migration_text):
    """Last description/label per object that the migration would set, as BigQuery would see it."""
    last = {}
    for b in re.findall(r"bq_sync_retry\s*<<\s*EOQ\n(.*?)\nEOQ", migration_text.replace("\r\n", NL), re.S):
        rc, o, _ = run(["bash"], "dataset=d\ntable=t\ncat <<EOQ\n" + b + "\nEOQ\n")
        for m in re.finditer(r'ALTER (?:TABLE|VIEW) d\.t\s*\nSET OPTIONS \(description="((?:[^"\\]|\\.)*)"\)', o):
            last["(table)"] = m.group(1)
        for m in re.finditer(r'SET OPTIONS \(labels=\[\("pipeline", "([^"]*)"\)\]\)', o):
            last["(label)"] = m.group(1)
        for m in re.finditer(r'ALTER COLUMN IF EXISTS (\w+) SET OPTIONS \(description="((?:[^"\\]|\\.)*)"\)', o):
            last[m.group(1)] = m.group(2)
    return last


def cmd_check(a):
    cfg = load_cfg(a.product)
    bad = 0
    for ds, t in tables_of(cfg):
        sp = schema_path(cfg, ds, t)
        d = json.load(open(sp, encoding="utf-8"))
        mp = os.path.join(os.path.dirname(sp), "migration.sh")
        last = decode_blocks(open(mp, "rb").read().decode("utf-8"))
        want = {"(table)": d["description"], "(label)": d["labels"].get("pipeline")}
        want.update({f["name"]: f.get("description", "") for f in d["schema"]["fields"]})
        for k, v in last.items():
            if k not in want:
                continue
            got = v if k == "(label)" else v.replace(BS + "n", NL).replace(BS + '"', '"').replace(BS + BS, BS)
            if got != want[k]:
                print("MISMATCH migration.sh vs schema.json:", t, k)
                bad += 1
        kw = "view" if is_view(t) else "table"
        for k, v in [("(table)", d["description"])] + [(f["name"], f.get("description", "")) for f in d["schema"]["fields"]]:
            if not v:
                print("BLANK description", t, k)
                bad += 1
                continue
            for e in validate_text(kw if k == "(table)" else "column", v, "%s.%s" % (t, k)):
                print("RULE", e)
                bad += 1
        if d["labels"].get("pipeline") != cfg["pipeline_label"]:
            print("LABEL", t, d["labels"].get("pipeline"), "!=", cfg["pipeline_label"])
            bad += 1
        for fn in (sp, mp):
            b = open(fn, "rb").read()
            if 0 < b.count(b"\r\n") != b.count(NL.encode()):
                print("MIXED line endings", fn)
                bad += 1
        rc, _, e = run(["bash", "-n", mp])
        if rc:
            print("SYNTAX", mp, e.strip()[:200])
            bad += 1
    print("check finished,", "no problems" if not bad else "%d problems" % bad)
    sys.exit(1 if bad else 0)


# ----------------------------------------------------------------------------- verify (live vs repo, after deploy)
def cmd_verify(a):
    cfg = load_cfg(a.product)
    bad = 0
    tabs = tables_of(cfg)
    jobs = [(e, ds, t) for (ds, t) in tabs for e in ENVS]
    with ThreadPoolExecutor(8) as ex:
        shown = dict(zip(jobs, ex.map(lambda j: bq_show(ENVS[j[0]], j[1], j[2]), jobs)))
    for ds, t in tabs:
        d = json.load(open(schema_path(cfg, ds, t), encoding="utf-8"))
        rc = {f["name"]: f.get("description", "") for f in d["schema"]["fields"]}
        for e in ENVS:
            live = shown[(e, ds, t)]
            if live is None:
                print("MISSING", e, t)
                bad += 1
                continue
            if live.get("description", "") != d["description"]:
                print("TABLE DESC differs", e, t)
                bad += 1
            if live.get("labels", {}).get("pipeline") != d["labels"].get("pipeline"):
                print("LABEL differs", e, t, live.get("labels"))
                bad += 1
            lc = {f["name"]: f.get("description", "") for f in live.get("schema", {}).get("fields", [])}
            for n, v in rc.items():
                if lc.get(n) != v:
                    print("COLUMN differs", e, t, n)
                    bad += 1
    print("verify finished,", "live matches the repo in dv, qa and pr" if not bad else "%d differences (not deployed yet?)" % bad)
    print("The BigQuery console, Knowledge Catalog and Sheets show line breaks as spaces; this reads the raw text.")
    sys.exit(1 if bad else 0)


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("validate", cmd_validate), ("extract", cmd_extract), ("flag", cmd_flag), ("sheet", cmd_sheet),
                     ("apply", cmd_apply), ("check", cmd_check), ("verify", cmd_verify), ("sources", cmd_sources)):
        p = sub.add_parser(name)
        p.add_argument("--product", required=True, help="short name, e.g. p3bill")
        p.add_argument("--team", default="c360", help="team folder under products/ and work/ (default c360)")
        p.set_defaults(fn=fn)
        if name == "apply":
            p.add_argument("--input", required=True, help="the reviewed sheet tab exported as TSV")
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--force", action="store_true")
            p.add_argument("--new-branch", action="store_true", help="create the branch from the current one")
    a = ap.parse_args()
    global TEAM
    TEAM = a.team
    a.fn(a)


if __name__ == "__main__":
    main()
