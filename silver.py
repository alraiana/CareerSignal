"""Bronze -> silver: standardize keys, clean, run data-quality checks, log rejected rows.

Reads the raw CSVs landed in bronze (synced locally), writes cleaned CSVs to the silver
directory plus two audit files:
    rejects.csv     every row removed, with table, reason and a row key
    dq_summary.csv  per table: rows in, rows out, rows rejected, and named check counts

Usage:
    aws s3 sync s3://$BUCKET/bronze ./bronze_local          # in CloudShell, or locally
    python pipeline/silver.py --bronze-dir bronze_local --silver-dir silver
    aws s3 sync ./silver s3://$BUCKET/silver                # publish silver
"""
import argparse
import logging
import re
import sys
from pathlib import Path

import pandas as pd

log = logging.getLogger("silver")

ONET_RE = re.compile(r"^\d{2}-\d{4}\.\d{2}$")
SOC_RE = re.compile(r"^\d{2}-\d{4}$")


class Audit:
    """Collects rejected rows and per-table check counts."""

    def __init__(self):
        self.rejects = []
        self.summary = []

    def reject(self, table, reason, df, key_cols):
        if df.empty:
            return
        keys = df[key_cols].astype(str).agg("|".join, axis=1)
        self.rejects.append(pd.DataFrame({"table": table, "reason": reason, "row_key": keys.values}))
        log.warning("%s: rejected %d rows (%s)", table, len(df), reason)

    def done(self, table, rows_in, rows_out, **checks):
        self.summary.append({"table": table, "rows_in": rows_in, "rows_out": rows_out,
                             "rows_rejected": rows_in - rows_out, **checks})
        log.info("%s: %d in, %d out %s", table, rows_in, rows_out, checks or "")

    def write(self, silver_dir):
        rej = pd.concat(self.rejects, ignore_index=True) if self.rejects else pd.DataFrame(
            columns=["table", "reason", "row_key"])
        rej.to_csv(silver_dir / "rejects.csv", index=False)
        pd.DataFrame(self.summary).to_csv(silver_dir / "dq_summary.csv", index=False)


def find(bronze_dir: Path, name: str) -> Path:
    hits = sorted(bronze_dir.rglob(name))
    if not hits:
        raise FileNotFoundError(f"{name} not found under {bronze_dir}")
    return hits[-1]  # latest date folder


def read(bronze_dir, name):
    return pd.read_csv(find(bronze_dir, name), encoding="utf-8-sig", dtype=str, keep_default_na=False)


def task_key(s: pd.Series) -> pd.Series:
    """Normalize task text so Anthropic and O*NET tasks can be joined."""
    return (s.str.lower().str.strip().str.replace(r"\s+", " ", regex=True).str.rstrip(". "))


def drop_bad(df, mask_bad, table, reason, key_cols, audit):
    audit.reject(table, reason, df[mask_bad], key_cols)
    return df[~mask_bad].copy()


def build_onet_occupation(bronze, audit):
    df = read(bronze, "occupation_data.csv").rename(columns={
        "O*NET-SOC Code": "onet_code", "Title": "title", "Description": "description"})
    n = len(df)
    df = drop_bad(df, ~df["onet_code"].str.match(ONET_RE), "onet_occupation", "bad_onet_code", ["onet_code"], audit)
    dup = df.duplicated("onet_code", keep="first")
    df = drop_bad(df, dup, "onet_occupation", "duplicate_onet_code", ["onet_code"], audit)
    df["soc_code"] = df["onet_code"].str[:7]
    df["major_group"] = df["soc_code"].str[:2]
    audit.done("onet_occupation", n, len(df))
    return df[["onet_code", "soc_code", "major_group", "title", "description"]]


def build_soc_exposure(bronze, audit):
    df = read(bronze, "job_exposure.csv").rename(columns={
        "occ_code": "soc_code", "observed_exposure": "observed_exposure"})
    n = len(df)
    df = drop_bad(df, ~df["soc_code"].str.match(SOC_RE), "soc_exposure", "bad_soc_code", ["soc_code"], audit)
    df["observed_exposure"] = pd.to_numeric(df["observed_exposure"], errors="coerce")
    null = df["observed_exposure"].isna()
    df = drop_bad(df, null, "soc_exposure", "null_or_non_numeric_exposure", ["soc_code"], audit)
    out_of_range = ~df["observed_exposure"].between(0, 1)
    df = drop_bad(df, out_of_range, "soc_exposure", "exposure_out_of_range_0_1", ["soc_code"], audit)
    dup = df.duplicated("soc_code", keep="first")
    df = drop_bad(df, dup, "soc_exposure", "duplicate_soc_code", ["soc_code"], audit)
    audit.done("soc_exposure", n, len(df))
    return df[["soc_code", "title", "observed_exposure"]]


def build_skills(bronze, audit):
    frames = []
    for fname, stype in (("essential_skills.csv", "essential"), ("transferable_skills.csv", "transferable")):
        df = read(bronze, fname).rename(columns={
            "O*NET-SOC Code": "onet_code", "Element ID": "element_id", "Element Name": "element_name",
            "Scale ID": "scale_id", "Data Value": "value", "Recommend Suppress": "suppress",
            "Not Relevant": "not_relevant"})
        df["skill_type"] = stype
        frames.append(df[["onet_code", "element_id", "element_name", "scale_id", "value",
                          "suppress", "not_relevant", "skill_type"]])
    df = pd.concat(frames, ignore_index=True)
    n = len(df)
    df = drop_bad(df, ~df["onet_code"].str.match(ONET_RE), "occupation_skill", "bad_onet_code",
                  ["onet_code", "element_id"], audit)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = drop_bad(df, df["value"].isna(), "occupation_skill", "null_value", ["onet_code", "element_id"], audit)
    df = drop_bad(df, df["suppress"].eq("Y"), "occupation_skill", "recommend_suppress", ["onet_code", "element_id"], audit)
    df = drop_bad(df, df["not_relevant"].eq("Y"), "occupation_skill", "not_relevant", ["onet_code", "element_id"], audit)
    df = df[df["scale_id"].isin(["IM", "LV"])]
    # Importance (IM) is rated 1-5, level (LV) 0-7
    bad_range = ((df["scale_id"] == "IM") & ~df["value"].between(1, 5)) | \
                ((df["scale_id"] == "LV") & ~df["value"].between(0, 7))
    df = drop_bad(df, bad_range, "occupation_skill", "value_out_of_range", ["onet_code", "element_id"], audit)

    skill = (df[["element_id", "element_name", "skill_type"]].drop_duplicates("element_id")
             .sort_values("element_id"))
    wide = df.pivot_table(index=["onet_code", "element_id"], columns="scale_id", values="value",
                          aggfunc="first").reset_index()
    wide = wide.rename(columns={"IM": "importance", "LV": "level"})
    for col in ("importance", "level"):
        if col not in wide:
            wide[col] = pd.NA
    audit.done("occupation_skill_rows", n, len(df), occupation_skill_pairs=len(wide), distinct_skills=len(skill))
    return skill, wide[["onet_code", "element_id", "importance", "level"]]


def build_tasks(bronze, audit):
    df = read(bronze, "task_statements.csv").rename(columns={
        "O*NET-SOC Code": "onet_code", "Task ID": "task_id", "Task": "task_text",
        "Task Type": "task_type", "Incumbents Responding": "incumbents"})
    n = len(df)
    df = drop_bad(df, ~df["onet_code"].str.match(ONET_RE), "task", "bad_onet_code", ["onet_code", "task_id"], audit)
    df = drop_bad(df, df["task_text"].str.strip().eq(""), "task", "empty_task_text", ["onet_code", "task_id"], audit)
    dup = df.duplicated(["onet_code", "task_id"], keep="first")
    df = drop_bad(df, dup, "task", "duplicate_task", ["onet_code", "task_id"], audit)
    df["task_key"] = task_key(df["task_text"])
    audit.done("task", n, len(df))
    return df[["onet_code", "task_id", "task_text", "task_type", "task_key"]]


def build_task_ai_usage(bronze, tasks, audit):
    auto = read(bronze, "automation_vs_augmentation_by_task.csv")
    pen = read(bronze, "task_penetration.csv")
    n_auto, n_pen = len(auto), len(pen)

    num = ["feedback_loop", "directive", "task_iteration", "validation", "learning", "filtered"]
    for c in num:
        auto[c] = pd.to_numeric(auto[c], errors="coerce")
    auto["task_key"] = task_key(auto["task_name"])
    auto = drop_bad(auto, auto[num].isna().any(axis=1), "task_ai_usage", "null_pattern_share", ["task_key"], audit)
    row_sum = auto[num].sum(axis=1)
    auto = drop_bad(auto, (row_sum - 1).abs() > 0.01, "task_ai_usage", "pattern_shares_do_not_sum_to_1", ["task_key"], audit)
    auto = drop_bad(auto, auto.duplicated("task_key", keep="first"), "task_ai_usage", "duplicate_task_key", ["task_key"], audit)
    auto["automation_share"] = (auto["directive"] + auto["feedback_loop"]).round(6)
    auto["augmentation_share"] = (auto["task_iteration"] + auto["validation"] + auto["learning"]).round(6)

    pen["penetration"] = pd.to_numeric(pen["penetration"], errors="coerce")
    pen["task_key"] = task_key(pen["task"])
    pen = drop_bad(pen, pen["penetration"].isna() | ~pen["penetration"].between(0, 1), "task_ai_usage",
                   "penetration_null_or_out_of_range", ["task_key"], audit)
    pen = pen.drop_duplicates("task_key")[["task_key", "penetration"]]

    merged = tasks[["onet_code", "task_id", "task_key"]].merge(
        auto[["task_key", *num, "automation_share", "augmentation_share"]], on="task_key", how="left"
    ).merge(pen, on="task_key", how="left")
    has_any = merged["directive"].notna() | merged["penetration"].notna()
    out = merged[has_any].copy()

    # Match rates: how many Anthropic task rows found an O*NET task
    matched_auto = auto["task_key"].isin(tasks["task_key"]).mean() if len(auto) else 0
    matched_pen = pen["task_key"].isin(tasks["task_key"]).mean() if len(pen) else 0
    unmatched_auto = auto[~auto["task_key"].isin(tasks["task_key"])]
    audit.reject("task_ai_usage", "no_matching_onet_task", unmatched_auto, ["task_key"])
    audit.done("task_ai_usage", n_auto + n_pen, len(out),
               auto_match_rate=round(float(matched_auto), 4), penetration_match_rate=round(float(matched_pen), 4))
    return out[["onet_code", "task_id", *num, "automation_share", "augmentation_share", "penetration"]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--bronze-dir", default="bronze_local")
    ap.add_argument("--silver-dir", default="silver")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    bronze, silver = Path(args.bronze_dir), Path(args.silver_dir)
    silver.mkdir(parents=True, exist_ok=True)
    audit = Audit()

    onet_occ = build_onet_occupation(bronze, audit)
    exposure = build_soc_exposure(bronze, audit)
    skill, occ_skill = build_skills(bronze, audit)
    tasks = build_tasks(bronze, audit)
    usage = build_task_ai_usage(bronze, tasks, audit)

    # Referential checks: every child row must point at a known onet_code
    known = set(onet_occ["onet_code"])
    for name, frame in (("occupation_skill", occ_skill), ("task", tasks), ("task_ai_usage", usage)):
        orphan = ~frame["onet_code"].isin(known)
        audit.reject(name, "orphan_onet_code", frame[orphan], ["onet_code"])
    occ_skill = occ_skill[occ_skill["onet_code"].isin(known)]
    tasks = tasks[tasks["onet_code"].isin(known)]
    usage = usage[usage["onet_code"].isin(known)]
    exp_orphans = (~exposure["soc_code"].isin(set(onet_occ["soc_code"]))).sum()
    audit.done("soc_exposure_vs_onet", len(exposure), len(exposure), soc_without_onet_match=int(exp_orphans))

    for name, frame in (("onet_occupation", onet_occ), ("soc_exposure", exposure), ("skill", skill),
                        ("occupation_skill", occ_skill), ("task", tasks.drop(columns=["task_key"])),
                        ("task_ai_usage", usage)):
        frame.to_csv(silver / f"{name}.csv", index=False)
    audit.write(silver)
    log.info("silver written to %s", silver)
    return 0


if __name__ == "__main__":
    sys.exit(main())
