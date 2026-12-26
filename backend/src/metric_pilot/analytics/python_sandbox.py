"""Controlled AST-validated Python sandbox subprocess runner for statistical modeling."""

import ast
import json
import os
import subprocess
import sys
import time
from typing import Any

from metric_pilot.analytics.dynamic_charts import sanitize_and_validate_echarts_option
from metric_pilot.observability.tracing import traced_span

_ALLOWED_IMPORTS = frozenset(
    {
        "math",
        "statistics",
        "datetime",
        "collections",
        "itertools",
        "functools",
        "decimal",
        "json",
        "re",
        "numpy",
    }
)

_BLOCKED_CALLS = frozenset(
    {
        "open",
        "eval",
        "exec",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "breakpoint",
        "input",
        "memoryview",
        "help",
        "exit",
        "quit",
    }
)

_MAX_CODE_CHARS = 12_000
_MAX_OUTPUT_CHARS = 65_536


class SandboxSecurityError(ValueError):
    """Raised when Python sandbox code violates AST security policy."""


def _is_allowed_module(name: str) -> bool:
    clean = (name or "").strip()
    if not clean:
        return False
    root = clean.split(".", 1)[0]
    if root == "numpy":
        return True
    return clean in _ALLOWED_IMPORTS or root in _ALLOWED_IMPORTS


def validate_sandbox_code(code: str) -> None:
    """Validate candidate Python code against import allowlist and dunder/call blacklists."""
    src = (code or "").strip()
    if not src:
        raise SandboxSecurityError("代码为空")
    if len(src) > _MAX_CODE_CHARS:
        raise SandboxSecurityError(f"代码长度超过上限（{_MAX_CODE_CHARS} 字符）")

    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Python 语法错误：{exc.msg}（第 {exc.lineno} 行）") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_module(alias.name):
                    raise SandboxSecurityError(f"沙箱禁止导入模块：{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                raise SandboxSecurityError("沙箱禁止相对导入")
            mod = node.module or ""
            if not _is_allowed_module(mod):
                raise SandboxSecurityError(f"沙箱禁止导入模块：{mod}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr.endswith("__"):
                raise SandboxSecurityError(f"沙箱禁止访问双下划线属性：{node.attr}")
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") or node.id.endswith("__"):
                raise SandboxSecurityError(f"沙箱禁止访问双下划线标识符：{node.id}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_CALLS:
                raise SandboxSecurityError(f"沙箱禁止调用危险函数：{node.func.id}")


_SANDBOX_RUNNER_SCRIPT = r'''
import builtins as _bi
import collections
import contextlib
import datetime
import decimal
import functools
import io
import itertools
import json
import math
import re
import statistics
import sys
import numpy as np

_ALLOWED = {
    "math", "statistics", "datetime", "collections", "itertools",
    "functools", "decimal", "json", "re", "numpy",
}

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("Relative imports are disabled in sandbox")
    root = name.split(".", 1)[0]
    if root not in _ALLOWED and name not in _ALLOWED:
        raise ImportError(f"Module not allowed in sandbox: {name}")
    return _bi.__import__(name, globals, locals, fromlist, level)

def _to_float_list(vals):
    out = []
    for v in vals:
        if v is None or isinstance(v, bool):
            continue
        try:
            fv = float(v)
            if math.isfinite(fv):
                out.append(fv)
        except Exception:
            continue
    return out

def linear_forecast(ys, horizon=3):
    arr = np.array(_to_float_list(ys), dtype=float)
    n = len(arr)
    if n < 2:
        last = float(arr[-1]) if n == 1 else 0.0
        return {
            "slope": 0.0, "intercept": round(last, 4), "r2": 0.0,
            "fitted": [round(last, 2)] * n,
            "forecast": [round(last, 2)] * max(1, int(horizon)),
        }
    xs = np.arange(n, dtype=float)
    slope, intercept = np.polyfit(xs, arr, 1)
    fitted = slope * xs + intercept
    ss_res = float(np.sum((arr - fitted) ** 2))
    ss_tot = float(np.sum((arr - np.mean(arr)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    h = max(1, min(24, int(horizon)))
    f_xs = np.arange(n, n + h, dtype=float)
    preds = slope * f_xs + intercept
    return {
        "slope": round(float(slope), 4),
        "intercept": round(float(intercept), 4),
        "r2": round(float(r2), 4),
        "fitted": [round(float(v), 2) for v in fitted],
        "forecast": [round(float(v), 2) for v in preds],
    }

def pearson_corr(xs, ys):
    pairs = []
    for x, y in zip(xs, ys):
        if x is None or y is None or isinstance(x, bool) or isinstance(y, bool):
            continue
        try:
            fx, fy = float(x), float(y)
            if math.isfinite(fx) and math.isfinite(fy):
                pairs.append((fx, fy))
        except Exception:
            continue
    n = len(pairs)
    if n < 3:
        return {"r": 0.0, "r2": 0.0, "n": n, "strength": "样本不足"}
    a = np.array([p[0] for p in pairs], dtype=float)
    b = np.array([p[1] for p in pairs], dtype=float)
    if np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return {"r": 0.0, "r2": 0.0, "n": n, "strength": "方差为零"}
    r = float(np.corrcoef(a, b)[0, 1])
    abs_r = abs(r)
    strength = "强相关" if abs_r >= 0.7 else ("中等相关" if abs_r >= 0.4 else "弱相关")
    return {"r": round(r, 4), "r2": round(r * r, 4), "n": n, "strength": strength}

def kmeans_cluster(points, k=3, seed=42, max_iter=50):
    arr = np.array(points, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    n = arr.shape[0]
    if n == 0:
        return {"labels": [], "centers": [], "counts": {}}
    k = max(1, min(int(k), n))
    means = np.mean(arr, axis=0)
    stds = np.std(arr, axis=0)
    stds[stds < 1e-12] = 1.0
    normed = (arr - means) / stds
    rng = np.random.default_rng(int(seed))
    idx = rng.choice(n, size=k, replace=False)
    centers = normed[idx].copy()
    labels = np.zeros(n, dtype=int)
    for _ in range(max_iter):
        dists = np.linalg.norm(normed[:, None, :] - centers[None, :, :], axis=2)
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            mask = labels == c
            if np.any(mask):
                centers[c] = np.mean(normed[mask], axis=0)
    orig_centers = centers * stds + means
    counts = {str(int(c)): int(np.sum(labels == c)) for c in range(k)}
    return {
        "labels": [int(v) for v in labels],
        "centers": [[round(float(x), 4) for x in row] for row in orig_centers],
        "counts": counts,
    }

def welch_ttest(sample_a, sample_b):
    a = np.array(_to_float_list(sample_a), dtype=float)
    b = np.array(_to_float_list(sample_b), dtype=float)
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return {"t_stat": 0.0, "df": 0.0, "mean_a": 0.0, "mean_b": 0.0, "p_approx": 1.0, "significant_95": False}
    ma, mb = float(np.mean(a)), float(np.mean(b))
    va, vb = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
    se_sq = va / na + vb / nb
    if se_sq < 1e-18:
        return {"t_stat": 0.0, "df": float(na + nb - 2), "mean_a": round(ma, 4), "mean_b": round(mb, 4), "p_approx": 1.0, "significant_95": False}
    t_stat = (ma - mb) / math.sqrt(se_sq)
    denom = ((va / na) ** 2) / max(1, na - 1) + ((vb / nb) ** 2) / max(1, nb - 1)
    df = (se_sq ** 2) / denom if denom > 1e-18 else float(na + nb - 2)
    # Normal approximation two-sided p-value using math.erfc (exact for large df)
    z = abs(t_stat)
    p_approx = math.erfc(z / math.sqrt(2.0))
    return {
        "t_stat": round(float(t_stat), 4),
        "df": round(float(df), 2),
        "mean_a": round(ma, 4),
        "mean_b": round(mb, 4),
        "diff": round(ma - mb, 4),
        "p_approx": round(float(p_approx), 6),
        "significant_95": bool(p_approx < 0.05),
    }

def _json_safe(obj, depth=0):
    if depth > 6:
        return str(obj)[:120]
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else round(obj, 6)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        fv = float(obj)
        return None if (math.isnan(fv) or math.isinf(fv)) else round(fv, 6)
    if isinstance(obj, np.ndarray):
        return _json_safe(obj.tolist(), depth + 1)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v, depth + 1) for k, v in list(obj.items())[:100]}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(x, depth + 1) for x in obj[:500]]
    return str(obj)[:200]

_SAFE_BUILTINS = {
    "__import__": _safe_import,
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "frozenset": frozenset,
    "int": int, "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "pow": pow, "print": print, "range": range,
    "reversed": reversed, "round": round, "set": set, "slice": slice,
    "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "Exception": Exception, "ValueError": ValueError, "ZeroDivisionError": ZeroDivisionError,
    "KeyError": KeyError, "TypeError": TypeError,
}

payload = json.loads(sys.stdin.read() or "{}")
code = payload.get("code", "")
datasets = payload.get("datasets", [])
rows = datasets[0].get("rows", []) if datasets else []

env = {
    "__builtins__": _SAFE_BUILTINS,
    "DATASETS": datasets,
    "ROWS": rows,
    "np": np,
    "math": math,
    "statistics": statistics,
    "datetime": datetime,
    "collections": collections,
    "itertools": itertools,
    "functools": functools,
    "decimal": decimal,
    "re": re,
    "linear_forecast": linear_forecast,
    "pearson_corr": pearson_corr,
    "kmeans_cluster": kmeans_cluster,
    "welch_ttest": welch_ttest,
}

buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        exec(compile(code, "<sandbox>", "exec"), env, env)
    raw_summary = env.get("RESULT")
    raw_table = env.get("RESULT_TABLE")
    raw_chart = env.get("CHART_OPTION")
    clean_table = None
    if isinstance(raw_table, dict) and isinstance(raw_table.get("columns"), list) and isinstance(raw_table.get("rows"), list):
        clean_table = {
            "columns": [str(c) for c in raw_table["columns"][:50]],
            "rows": _json_safe(raw_table["rows"][:500]),
        }
    out = {
        "ok": True,
        "stdout": buf.getvalue()[:16000],
        "summary": _json_safe(raw_summary) if isinstance(raw_summary, dict) else ({ "value": _json_safe(raw_summary) } if raw_summary is not None else {}),
        "table": clean_table,
        "chart_option": _json_safe(raw_chart) if isinstance(raw_chart, dict) else None,
        "error": None,
    }
except Exception as exc:
    out = {
        "ok": False,
        "stdout": buf.getvalue()[:8000],
        "summary": {},
        "table": None,
        "chart_option": None,
        "error": f"{type(exc).__name__}: {exc}"[:1000],
    }

sys.stdout.write(json.dumps(out, ensure_ascii=False))
'''


def _minimal_subprocess_env() -> dict[str, str]:
    """Build a secret-free environment for the isolated sandbox child process."""
    env = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "PYTHONNOUSERSITE": "1",
    }
    # Required by Windows C runtime / DLL loader for numpy
    for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH"):
        if key == "PATH":
            # Only keep base OS path minimal if needed; never pass custom secrets
            continue
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def execute_python_sandbox(
    code: str,
    datasets: list[dict[str, Any]],
    *,
    timeout_seconds: int = 8,
    max_rows: int = 5000,
    chart_title: str = "Python 建模分析",
) -> dict[str, Any]:
    """Validate and execute Python modeling code in an isolated, secret-free subprocess."""
    started = time.perf_counter()
    with traced_span("sandbox.ast_check", attributes={"mp.agent": "python_sandbox"}):
        try:
            validate_sandbox_code(code)
        except SandboxSecurityError as exc:
            return {
                "ok": False,
                "code": code,
                "stdout": "",
                "summary": {},
                "table": None,
                "chart_option": None,
                "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
                "error": str(exc),
            }

    trimmed_datasets = [
        {
            "sub_query": str(ds.get("sub_query") or ""),
            "columns": list(ds.get("columns") or []),
            "rows": list(ds.get("rows") or [])[:max_rows],
        }
        for ds in datasets[:4]
    ]
    stdin_payload = json.dumps(
        {"code": code, "datasets": trimmed_datasets}, ensure_ascii=False, default=str
    )
    timeout = max(1, min(30, int(timeout_seconds)))

    with traced_span(
        "sandbox.subprocess_exec",
        attributes={"mp.agent": "python_sandbox", "mp.timeout_s": timeout},
    ):
        try:
            proc = subprocess.run(
                [sys.executable, "-c", _SANDBOX_RUNNER_SCRIPT],
                input=stdin_payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=_minimal_subprocess_env(),
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "code": code,
                "stdout": "",
                "summary": {},
                "table": None,
                "chart_option": None,
                "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
                "error": f"沙箱执行超时（超过 {timeout} 秒已强制终止）",
            }
        except Exception as exc:
            return {
                "ok": False,
                "code": code,
                "stdout": "",
                "summary": {},
                "table": None,
                "chart_option": None,
                "elapsed_ms": max(1, int((time.perf_counter() - started) * 1000)),
                "error": f"沙箱启动失败：{exc}",
            }

    elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
    raw_out = (proc.stdout or "")[:_MAX_OUTPUT_CHARS].strip()
    if proc.returncode != 0 and not raw_out:
        return {
            "ok": False,
            "code": code,
            "stdout": "",
            "summary": {},
            "table": None,
            "chart_option": None,
            "elapsed_ms": elapsed_ms,
            "error": (proc.stderr or "沙箱进程异常退出")[:800],
        }

    try:
        parsed = json.loads(raw_out)
    except Exception:
        return {
            "ok": False,
            "code": code,
            "stdout": raw_out[:4000],
            "summary": {},
            "table": None,
            "chart_option": None,
            "elapsed_ms": elapsed_ms,
            "error": f"沙箱输出解析失败：{(proc.stderr or raw_out)[:400]}",
        }

    chart_opt = parsed.get("chart_option")
    clean_chart: dict[str, Any] | None = None
    if isinstance(chart_opt, dict) and chart_opt:
        validated_opt, _ = sanitize_and_validate_echarts_option(
            chart_opt, title=chart_title, rows=[]
        )
        if validated_opt is not None:
            clean_chart = validated_opt

    return {
        "ok": bool(parsed.get("ok")),
        "code": code,
        "stdout": str(parsed.get("stdout") or ""),
        "summary": parsed.get("summary") if isinstance(parsed.get("summary"), dict) else {},
        "table": parsed.get("table") if isinstance(parsed.get("table"), dict) else None,
        "chart_option": clean_chart,
        "elapsed_ms": elapsed_ms,
        "error": parsed.get("error"),
    }
