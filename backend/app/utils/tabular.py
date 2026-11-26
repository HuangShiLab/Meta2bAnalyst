"""Small shared helpers for reading user-uploaded tabular files."""
import pandas as pd

# User files come from Excel/Windows exports in mixed encodings: plain UTF-8,
# UTF-8 with BOM, GBK (a Chinese-locale Excel export wrote the column name
# "PPD≥3" as GBK bytes that broke UTF-8 parsing), Windows-1252, and finally
# latin-1 which never fails. UnicodeDecodeError moves to the next encoding;
# structural failures move to the next delimiter.
ENCODINGS = ("utf-8", "utf-8-sig", "gbk", "cp1252", "latin-1")


def normalize_sample_index(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a sample-indexed frame's index to stripped strings.

    Purely numeric sample IDs (1007, 1010, ...) get parsed as int64 by the
    metadata reader while feature-table column labels stay strings, so every
    ``index.intersection(columns)`` came back empty -- alpha diversity
    silently lost its group statistics and box plots, and PERMANOVA failed
    with a misleading "table is probably transposed" error. Integral floats
    are cast through int first so IDs don't render as "1007.0".
    """
    idx = df.index
    if str(idx.dtype).startswith("float"):
        try:
            if (idx == idx.astype("int64")).all():
                idx = idx.astype("int64")
        except (ValueError, TypeError):
            pass
    df.index = idx.astype(str).str.strip()
    return df


def _detect_sep(path) -> str:
    """Deterministic delimiter pick: majority count on the header line.

    pandas' csv.Sniffer (sep=None) mispicks ',' when a *tab*-separated file
    carries commas inside free-text headers (e.g. the HMP2 questionnaire
    column "In the past 6 months, have you used antibiotics?"), silently
    collapsing every column after the first. Counting delimiters on the
    header line is unambiguous for the exports this platform accepts.
    """
    line = ""
    for encoding in ENCODINGS:
        try:
            with open(path, "r", encoding=encoding) as fh:
                line = fh.readline()
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            break
    return "\t" if line.count("\t") >= line.count(",") else ","


def _read_first_success(path, index_col, seps, read_csv_kwargs) -> pd.DataFrame:
    """Try every delimiter × encoding combination until one parses."""
    last_error = None
    for sep in seps:
        for encoding in ENCODINGS:
            try:
                kwargs = dict(read_csv_kwargs)
                kwargs.setdefault("encoding", encoding)
                df = pd.read_csv(path, sep=sep, engine="python", index_col=index_col, **kwargs)
                return normalize_sample_index(df)
            except UnicodeDecodeError as e:
                last_error = e
                continue  # wrong encoding, same delimiter
            except Exception as e:
                last_error = e
                break  # wrong delimiter/structure, next delimiter
    raise last_error if last_error else ValueError(f"Could not parse {path}")


def read_delimited(path, **kwargs) -> pd.DataFrame:
    """Read a TSV *or* CSV keeping every column (delimiter sniffed).

    Same rationale as read_indexed_table, for tables whose first column is
    data (e.g. strain tables: sample_id, species, strain, abundance) rather
    than an index.
    """
    return _read_first_success(path, index_col=None, seps=(_detect_sep(path), "\t", ","), read_csv_kwargs=kwargs)


def read_indexed_table(path, index_col: int = 0) -> pd.DataFrame:
    """Read a TSV *or* CSV into a DataFrame indexed by its first column.

    Uploads accept both delimiters, so the historical "try tab, fall back to
    comma" dance is not enough: ``pd.read_csv(sep='\\t')`` on a comma file
    does NOT raise — it silently returns whole lines as the index, which
    zeroed out every sample-ID match downstream. The delimiter is picked by
    counting tabs vs commas on the header line (``_detect_sep``); the pandas
    sniffer is deliberately avoided because it mispicks ',' for TSV files
    whose headers contain free-text commas (HMP2 questionnaire columns).
    Single-column files default to tab, then comma. Encodings fall back the
    same way (see ENCODINGS).
    """
    return _read_first_success(path, index_col=index_col, seps=(_detect_sep(path), "\t", ","), read_csv_kwargs={})
