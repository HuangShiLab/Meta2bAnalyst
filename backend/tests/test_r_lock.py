"""Every in-process R call holds the one R lock.

Embedded R is not thread-safe and the executor runs independent steps of a
plan in a thread pool.  The 80-module execution matrix crashed the interpreter
("R_Reprotect: only 0 protected items" / "unable to initialize the JIT") when
batch_correction's own rpy2 bootstrap ran next to an R-backed marker module.
The services that bring their own rpy2 bootstrap (rather than going through
r_analysis) therefore wrap their R functions in ``with_r_lock``.
"""
import ast
import concurrent.futures
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"

#: modules whose R session lives in a child process (r_isolated), not this one
_NOT_IN_THIS_PROCESS = {"r_wgcna_core.py", "r_mixomics.py"}
#: helpers that only read Python-side objects or set up the thread, no R evaluation
_NO_R_EVAL = {"with_r_lock", "ensure_rpy2_thread_context", "r_py", "r_list_get"}
_LOCK_DECORATORS = {"with_r_lock", "_with_r_lock"}     # ancom_bc has its own wrapper


def test_every_in_process_r_function_holds_the_shared_lock():
    offenders, guarded = [], 0
    for path in sorted(SERVICES.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        if "import rpy2.robjects" not in src or path.name in _NOT_IN_THIS_PROCESS:
            continue
        for node in ast.parse(src).body:
            if not isinstance(node, ast.FunctionDef) or node.name in _NO_R_EVAL:
                continue
            uses_r = any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "ro"
                         for n in ast.walk(node))
            if not uses_r:
                continue
            guarded += 1
            if not any(isinstance(d, ast.Name) and d.id in _LOCK_DECORATORS for d in node.decorator_list):
                offenders.append(f"{path.name}:{node.name}")
    assert guarded >= 15, guarded                 # the scan really covers the R entry points
    assert not offenders, f"R calls without the shared lock: {offenders}"


def test_with_r_lock_holds_the_lock_in_worker_threads_and_returns_the_value():
    from app.services.r_analysis import R_LOCK, with_r_lock

    held = []

    @with_r_lock
    def work(x):
        held.append(bool(R_LOCK._is_owned()))
        return x * 2

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(work, range(40))) == [2 * i for i in range(40)]
    assert len(held) == 40 and all(held)
    assert not R_LOCK._is_owned()            # released afterwards
