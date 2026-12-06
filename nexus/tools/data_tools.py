"""Data-analysis function tools (pandas / matplotlib). All paths are workspace-relative."""
from __future__ import annotations

import json
from typing import Optional

import pandas as pd
from agents import function_tool

from nexus.tools.common import rel, workspace_path

MAX_PREVIEW_ROWS = 8


def _load(path: str, sheet: Optional[str] = None) -> pd.DataFrame:
    p = workspace_path(path, must_exist=True)
    suffix = p.suffix.lower()
    if suffix in (".csv", ".txt"):
        return pd.read_csv(p, sep=None, engine="python")
    if suffix == ".tsv":
        return pd.read_csv(p, sep="\t")
    if suffix in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(p, sheet_name=sheet or 0)
    if suffix == ".json":
        try:
            return pd.read_json(p)
        except ValueError:
            return pd.json_normalize(json.loads(p.read_text(encoding="utf-8")))
    raise ValueError(f"Unsupported file type: {suffix} (use csv, tsv, xlsx, json)")


def _save(df: pd.DataFrame, path: str) -> str:
    p = workspace_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    suffix = p.suffix.lower()
    if suffix == ".xlsx":
        df.to_excel(p, index=False)
    elif suffix == ".json":
        df.to_json(p, orient="records", indent=2)
    else:
        df.to_csv(p, index=False)
    return rel(p)


@function_tool
def profile_dataset(path: str, sheet: Optional[str] = None) -> str:
    """Profile a CSV/Excel/JSON file: shape, column types, missing values, duplicates, numeric stats, preview.

    Args:
        path: Workspace-relative path to the data file.
        sheet: Excel sheet name (optional).
    """
    try:
        df = _load(path, sheet)
    except Exception as e:
        return f"Error: {e}"
    info = [f"File: {path}", f"Rows: {len(df)}  Columns: {df.shape[1]}", f"Duplicate rows: {int(df.duplicated().sum())}", "", "Columns:"]
    for c in df.columns:
        info.append(f"- {c}: {df[c].dtype}, missing={int(df[c].isna().sum())}, unique={int(df[c].nunique())}")
    num = df.select_dtypes("number")
    if not num.empty:
        info += ["", "Numeric summary:", num.describe().T.round(3).to_string()]
    info += ["", f"First {MAX_PREVIEW_ROWS} rows:", df.head(MAX_PREVIEW_ROWS).to_string()]
    return "\n".join(info)


@function_tool
def clean_dataset(path: str, output_path: str, drop_duplicates: bool = True, strip_text: bool = True,
                  numeric_fill: str = "none", drop_empty_columns: bool = True) -> str:
    """Clean a dataset and save the result. Returns a report of every change made.

    Args:
        path: Workspace-relative input file (csv/xlsx/json).
        output_path: Workspace-relative output file (csv, xlsx or json).
        drop_duplicates: Remove exact duplicate rows.
        strip_text: Trim whitespace in text columns and convert empty strings to missing.
        numeric_fill: How to fill missing numeric values: 'none', 'median' or 'mean'.
        drop_empty_columns: Remove columns that are entirely empty.
    """
    try:
        df = _load(path)
    except Exception as e:
        return f"Error: {e}"
    report = [f"Input rows={len(df)} cols={df.shape[1]}"]
    if strip_text:
        for c in df.select_dtypes(include=["object", "string"]).columns:
            df[c] = df[c].astype("string").str.strip().replace("", pd.NA)
        report.append("Stripped whitespace in text columns")
    if drop_empty_columns:
        empty = [c for c in df.columns if df[c].isna().all()]
        df = df.drop(columns=empty)
        if empty:
            report.append(f"Dropped empty columns: {empty}")
    if drop_duplicates:
        n = int(df.duplicated().sum())
        df = df.drop_duplicates()
        report.append(f"Removed {n} duplicate rows")
    if numeric_fill in ("median", "mean"):
        for c in df.select_dtypes("number").columns:
            n = int(df[c].isna().sum())
            if n:
                df[c] = df[c].fillna(df[c].median() if numeric_fill == "median" else df[c].mean())
                report.append(f"Filled {n} missing values in '{c}' with {numeric_fill}")
    saved = _save(df, output_path)
    report.append(f"Output rows={len(df)} cols={df.shape[1]} saved to {saved}")
    return "\n".join(report)


@function_tool
def aggregate_dataset(path: str, group_by: list[str], metrics: list[str], agg: str = "mean", top_n: int = 20) -> str:
    """Group a dataset and aggregate numeric columns.

    Args:
        path: Workspace-relative data file.
        group_by: Column names to group by.
        metrics: Numeric columns to aggregate.
        agg: One of sum, mean, median, min, max, count, std.
        top_n: Maximum rows returned (sorted by the first metric, descending).
    """
    if agg not in {"sum", "mean", "median", "min", "max", "count", "std"}:
        return "Error: agg must be one of sum, mean, median, min, max, count, std"
    try:
        df = _load(path)
        out = df.groupby(group_by)[metrics].agg(agg).sort_values(metrics[0], ascending=False).head(top_n)
        return out.round(3).to_string()
    except Exception as e:
        return f"Error: {e}"


@function_tool
def correlation_report(path: str, min_abs: float = 0.3) -> str:
    """List notable correlations between numeric columns.

    Args:
        path: Workspace-relative data file.
        min_abs: Only report |r| >= this value.
    """
    try:
        corr = _load(path).select_dtypes("number").corr()
    except Exception as e:
        return f"Error: {e}"
    pairs = []
    cols = list(corr.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = corr.loc[a, b]
            if pd.notna(r) and abs(r) >= min_abs:
                pairs.append((abs(r), a, b, r))
    pairs.sort(reverse=True)
    if not pairs:
        return f"No correlations with |r| >= {min_abs}."
    return "\n".join(f"{a} vs {b}: r={r:+.3f}" for _, a, b, r in pairs[:25])


@function_tool
def create_chart(path: str, kind: str, x: str, y: Optional[str], output_path: str, title: str = "",
                 aggregate: Optional[str] = None) -> str:
    """Create a chart image (PNG) from a dataset.

    Args:
        path: Workspace-relative data file.
        kind: One of line, bar, scatter, hist, box, pie.
        x: Column for the x axis (or the values for hist/box/pie categories).
        y: Column for the y axis (not needed for hist; optional for pie/bar counts).
        output_path: Workspace-relative PNG path, e.g. 'outputs/sales.png'.
        title: Chart title.
        aggregate: Optionally aggregate y by x first (sum, mean, count).
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    try:
        df = _load(path)
        if aggregate in ("sum", "mean", "count", "median") and y:
            df = df.groupby(x, as_index=False)[y].agg(aggregate)
        fig, ax = plt.subplots(figsize=(9, 5.5))
        if kind == "line":
            ax.plot(df[x], df[y], marker="o")
        elif kind == "bar":
            if y:
                ax.bar(df[x].astype(str), df[y])
            else:
                df[x].value_counts().head(20).plot.bar(ax=ax)
            plt.xticks(rotation=45, ha="right")
        elif kind == "scatter":
            ax.scatter(df[x], df[y], alpha=0.7)
        elif kind == "hist":
            ax.hist(df[x].dropna(), bins=20)
        elif kind == "box":
            if y:
                df.boxplot(column=y, by=x, ax=ax)
            else:
                ax.boxplot(df[x].dropna())
        elif kind == "pie":
            (df.groupby(x)[y].sum() if y else df[x].value_counts()).head(10).plot.pie(ax=ax, autopct="%1.0f%%")
            ax.set_ylabel("")
        else:
            return "Error: kind must be line, bar, scatter, hist, box or pie"
        ax.set_title(title or f"{kind}: {y or ''} vs {x}")
        if kind not in ("pie",):
            ax.set_xlabel(x)
            if y and kind != "hist":
                ax.set_ylabel(y)
        fig.tight_layout()
        out = workspace_path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, dpi=140)
        plt.close(fig)
        return f"Chart saved to {rel(out)}"
    except Exception as e:
        return f"Error creating chart: {type(e).__name__}: {e}"


DATA_TOOLS = [profile_dataset, clean_dataset, aggregate_dataset, correlation_report, create_chart]
