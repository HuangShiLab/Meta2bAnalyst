"""
Meta2bAnalyst - run an R-backed function in a short-lived child process.

Why this exists
---------------
R code called through rpy2 shares the worker's own process, and Python cannot
interrupt it.  R's ``setTimeLimit`` (used by the WGCNA and mixOmics wrappers
as a stage budget) only fires at interrupt check points, so a routine that
spends long stretches inside C code (hclust, the dynamic tree cut, LAPACK) can
pin a worker forever.  This was observed once in the full test suite:
``WGCNA::blockwiseModules`` ran more than fifteen minutes of CPU on a
50-feature table, while the same call on the same data finished in about a
second when the test ran alone.  A child process gives the call a hard
wall-clock limit and keeps a wedged R session out of the worker.

The child is a plain ``python -c`` that imports the given module and function
(the module must therefore be importable on its own and free of import-time
side effects), calls it with the pickled arguments and pickles the result.
Set ``M2B_R_IN_PROCESS=1`` to keep every call in the calling process (R's own
stage limits then are the only guard).
"""
import logging
import os
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

#: set in the child, so the function it calls does not spawn another child
CHILD_ENV = "M2B_R_CHILD"
#: "1" disables isolation: every R call stays in this process
IN_PROCESS_ENV = "M2B_R_IN_PROCESS"

_CHILD_CODE = r'''
import pickle, sys
module, function, payload, out_path = sys.argv[1:5]
with open(payload, "rb") as fh:
    args, kwargs = pickle.load(fh)
mod = __import__(module, fromlist=[function])
out = getattr(mod, function)(*args, **kwargs)
with open(out_path, "wb") as fh:
    pickle.dump(out, fh, protocol=pickle.HIGHEST_PROTOCOL)
'''


def in_child() -> bool:
    return os.environ.get(CHILD_ENV) == "1"


def isolation_enabled() -> bool:
    """Whether R calls should be run in a child process from here."""
    return not in_child() and os.environ.get(IN_PROCESS_ENV) != "1"


def _package_root() -> Path:
    """Directory that holds the ``app`` package (the backend root)."""
    return Path(__file__).resolve().parents[2]


def _last_progress(progress_file: Optional[str]) -> str:
    if not progress_file:
        return ""
    try:
        lines = [ln for ln in Path(progress_file).read_text().splitlines() if ln.strip()]
    except OSError:
        return ""
    return lines[-1] if lines else ""


def run_isolated(module: str,
                 function: str,
                 args: Tuple[Any, ...],
                 kwargs: Dict[str, Any],
                 timeout: float,
                 label: str,
                 progress_file: Optional[str] = None) -> Any:
    """Call ``module.function(*args, **kwargs)`` in a child process.

    Raises ``TimeoutError`` when the child exceeds ``timeout`` seconds (the
    child is killed) and ``RuntimeError`` when it exits with an error; the
    caller decides what a disclosed fallback looks like.
    """
    with tempfile.TemporaryDirectory(prefix="m2b-r-") as tmp:
        payload, out = Path(tmp) / "payload.pkl", Path(tmp) / "out.pkl"
        with open(payload, "wb") as fh:
            pickle.dump((args, kwargs), fh, protocol=pickle.HIGHEST_PROTOCOL)
        env = dict(os.environ)
        env[CHILD_ENV] = "1"
        root = str(_package_root())
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        command = [sys.executable, "-c", _CHILD_CODE, module, function, str(payload), str(out)]
        try:
            proc = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True,
                                  timeout=float(timeout))
        except subprocess.TimeoutExpired:
            last = _last_progress(progress_file)
            raise TimeoutError(
                f"{label} did not finish within {timeout:.0f} s in its R process and was stopped "
                f"(last stage reached: {last or 'R start-up'})"
            ) from None
        if proc.returncode != 0:
            tail = " | ".join((proc.stderr or "").strip().splitlines()[-3:])[:500]
            raise RuntimeError(f"{label} failed in its R process: {tail or 'no error output'}")
        with open(out, "rb") as fh:
            return pickle.load(fh)
