"""Row-level security (RLS) SQL injection and deterministic sensitive-column masking."""

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlglot import exp, parse_one
from sqlglot.optimizer.scope import traverse_scope

from metric_pilot.db.models import KbAccessPolicyModel

_PHONE_RE = re.compile(r"^\+?\d[\d\s-]{6,18}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class RlsRule:
    """Restricts rows of a table where column_name must be within allowed_values."""

    table_name: str
    column_name: str
    allowed_values: tuple[str, ...]


@dataclass(frozen=True)
class MaskRule:
    """Masks sensitive output values in query results."""

    table_name: str
    column_name: str
    strategy: str = "redact"


def _sqlglot_dialect(dialect: str) -> str:
    d = (dialect or "postgres").strip().lower()
    if d == "mssql":
        return "tsql"
    if d in {"starrocks", "doris", "mysql", "clickhouse"}:
        return d
    return "postgres"


def _build_rls_predicate(
    qualifier: str, column_name: str, allowed_values: tuple[str, ...]
) -> exp.Expression:
    if not allowed_values:
        return exp.EQ(this=exp.Literal.number(1), expression=exp.Literal.number(0))
    col_expr = (
        exp.column(column_name, table=qualifier)
        if qualifier
        else exp.column(column_name)
    )
    literals = [exp.Literal.string(str(v)) for v in allowed_values]
    if len(literals) == 1:
        return exp.EQ(this=col_expr, expression=literals[0])
    return exp.In(this=col_expr, expressions=literals)


def apply_rls_to_sql(
    sql: str,
    *,
    dialect: str = "postgres",
    rules: list[RlsRule],
) -> str:
    """Inject row-level security predicates into every matching SELECT scope using sqlglot AST."""
    if not rules or not (sql or "").strip():
        return sql

    sg_dialect = _sqlglot_dialect(dialect)
    stmt = parse_one(sql, read=sg_dialect)
    rules_by_table: dict[str, list[RlsRule]] = {}
    for rule in rules:
        tkey = (rule.table_name or "").strip().lower()
        rules_by_table.setdefault(tkey, []).append(rule)

    for scope in traverse_scope(stmt):
        select_expr = scope.expression
        if not isinstance(select_expr, exp.Select):
            continue
        predicates: list[exp.Expression] = []
        for alias_or_name, source in scope.selected_sources.values():
            if not isinstance(source, exp.Table):
                continue
            real_table = (source.name or "").strip().lower()
            matched_rules = [
                *rules_by_table.get(real_table, []),
                *rules_by_table.get("", []),
            ]
            qualifier = source.alias_or_name or alias_or_name or source.name
            for rule in matched_rules:
                predicates.append(
                    _build_rls_predicate(qualifier, rule.column_name, rule.allowed_values)
                )

        if predicates:
            combined = predicates[0]
            for pred in predicates[1:]:
                combined = exp.and_(combined, pred)
            existing_where = select_expr.args.get("where")
            if isinstance(existing_where, exp.Where) and existing_where.this is not None:
                existing_where.set("this", exp.and_(exp.paren(existing_where.this), combined))
            else:
                select_expr.set("where", exp.Where(this=combined))

    return stmt.sql(dialect=sg_dialect)


def mask_value(value: Any, strategy: str = "redact") -> Any:
    """Deterministically mask a single sensitive cell value."""
    if value is None:
        return None
    text = str(value)
    if not text:
        return text
    strat = (strategy or "redact").strip().lower()

    if strat == "phone":
        digits = re.sub(r"\D", "", text)
        if len(digits) >= 7:
            return f"{digits[:3]}****{digits[-4:]}"
        return "***"
    if strat == "email":
        if "@" in text:
            local, domain = text.split("@", 1)
            prefix = local[:2] if len(local) > 2 else local[:1]
            return f"{prefix}***@{domain}"
        return "***"
    if strat == "id_card":
        if len(text) >= 10:
            return f"{text[:4]}**********{text[-4:]}"
        return "****"
    if strat == "bank_card":
        digits = re.sub(r"\D", "", text)
        if len(digits) >= 10:
            return f"{digits[:4]} **** **** {digits[-4:]}"
        return "****"
    if strat == "name":
        n = len(text)
        if n >= 3:
            return f"{text[0]}{'*' * (n - 2)}{text[-1]}"
        if n == 2:
            return f"{text[0]}*"
        return "*"
    if strat == "hash":
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
        return f"sha256:{digest}"
    # Default: redact
    return "***已脱敏***"


def resolve_sql_mask_targets(
    sql: str,
    *,
    dialect: str,
    rules: list[MaskRule],
) -> tuple[list[str], dict[str, str]]:
    """Inspect SQL AST to resolve referenced tables and aliased/expression mask targets."""
    if not rules or not (sql or "").strip():
        return [], {}
    try:
        stmt = parse_one(sql, read=_sqlglot_dialect(dialect))
    except Exception:
        return [], {}

    referenced_tables: list[str] = []
    alias_to_table: dict[str, str] = {}
    for tbl in stmt.find_all(exp.Table):
        real_name = (tbl.name or "").strip().lower()
        if not real_name:
            continue
        if real_name not in referenced_tables:
            referenced_tables.append(real_name)
        alias_to_table[real_name] = real_name
        alias_name = (tbl.alias_or_name or "").strip().lower()
        if alias_name:
            alias_to_table[alias_name] = real_name

    select_expr = stmt if isinstance(stmt, exp.Select) else stmt.find(exp.Select)
    if not isinstance(select_expr, exp.Select):
        return referenced_tables, {}

    extra_strategies: dict[str, str] = {}
    ref_set = set(referenced_tables)
    for proj in select_expr.expressions:
        if isinstance(proj, exp.Star):
            continue
        out_name = (proj.alias_or_name or "").strip().lower()
        if not out_name:
            continue
        for col_node in proj.find_all(exp.Column):
            col_name = (col_node.name or "").strip().lower()
            if not col_name:
                continue
            qual = (col_node.table or "").strip().lower()
            resolved_table = alias_to_table.get(qual, qual) if qual else ""
            matched = False
            for rule in rules:
                r_col = (rule.column_name or "").strip().lower()
                if r_col != col_name:
                    continue
                r_tbl = (rule.table_name or "").strip().lower()
                if (
                    not r_tbl
                    or (resolved_table and resolved_table == r_tbl)
                    or (not resolved_table and r_tbl in ref_set)
                ):
                    extra_strategies[out_name] = rule.strategy
                    matched = True
                    break
            if matched:
                break

    return referenced_tables, extra_strategies


_SENSITIVE_COL_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("phone", re.compile(r"(phone|mobile|tel|cell|contact_no|手机|电话)", re.IGNORECASE), "疑似手机号/联系电话"),
    ("email", re.compile(r"(email|e_mail|mail|邮箱)", re.IGNORECASE), "疑似电子邮箱"),
    ("id_card", re.compile(r"(id_card|id_no|identity|ssn|passport|身份证|证件号)", re.IGNORECASE), "疑似身份/证件号码"),
    ("bank_card", re.compile(r"(bank_card|card_no|iban|bank_account|银行卡|卡号)", re.IGNORECASE), "疑似银行卡/金融账号"),
    ("name", re.compile(r"(real_name|full_name|contact_name|customer_name|employee_name|姓名|联系人)", re.IGNORECASE), "疑似个人/客户姓名"),
    (
        "redact",
        re.compile(
            r"(password|passwd|secret|token|salary|wage|unit_cost|cost_price|purchase_price|address|home_addr|密码|薪资|工资|底价|单位成本|采购成本|地址)",
            re.IGNORECASE,
        ),
        "疑似敏感业务/隐私字段",
    ),
]


def detect_sensitive_columns(
    catalog: dict[str, Any],
    existing_mask_rules: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Scan a KB catalog and recommend column-masking policies for sensitive fields."""
    existing_set = {(t.strip().lower(), c.strip().lower()) for t, c in existing_mask_rules}
    suggestions: list[dict[str, Any]] = []
    for tbl in catalog.get("tables") or []:
        tbl_name = str(tbl.get("name") or "").strip()
        if not tbl_name:
            continue
        tbl_lower = tbl_name.lower()
        for col in tbl.get("columns") or []:
            col_name = str(col.get("name") or "").strip()
            if not col_name:
                continue
            desc = str(col.get("description") or "").strip()
            haystack = f"{col_name} {desc}"
            for strategy, pattern, reason in _SENSITIVE_COL_PATTERNS:
                if pattern.search(haystack):
                    col_lower = col_name.lower()
                    already_protected = (
                        (tbl_lower, col_lower) in existing_set
                        or ("", col_lower) in existing_set
                    )
                    suggestions.append(
                        {
                            "table_name": tbl_name,
                            "column_name": col_name,
                            "description": desc,
                            "suggested_strategy": strategy,
                            "reason": reason,
                            "already_protected": already_protected,
                        }
                    )
                    break
    return suggestions


def apply_column_masking(
    columns: list[str],
    rows: list[dict[str, Any]],
    rules: list[MaskRule],
    *,
    referenced_tables: list[str] | None = None,
    extra_col_strategies: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Mask matching columns in serialized query result rows."""
    if (not rules and not extra_col_strategies) or not rows:
        return rows

    ref_set = {t.lower() for t in referenced_tables} if referenced_tables else None
    col_strategies: dict[str, str] = {}
    for rule in rules:
        tkey = (rule.table_name or "").strip().lower()
        if tkey and ref_set is not None and tkey not in ref_set:
            continue
        ckey = (rule.column_name or "").strip().lower()
        if ckey:
            col_strategies[ckey] = rule.strategy
    if extra_col_strategies:
        for k, v in extra_col_strategies.items():
            ckey = (k or "").strip().lower()
            if ckey:
                col_strategies[ckey] = v

    if not col_strategies:
        return rows

    target_cols = [c for c in columns if c.lower() in col_strategies]
    if not target_cols:
        # Also catch keys present in row dicts even if columns list omitted them
        for key in rows[0].keys():
            if key.lower() in col_strategies and key not in target_cols:
                target_cols.append(key)
    if not target_cols:
        return rows

    masked_rows: list[dict[str, Any]] = []
    for row in rows:
        updated = dict(row)
        for col in target_cols:
            if col in updated:
                updated[col] = mask_value(updated[col], col_strategies[col.lower()])
        masked_rows.append(updated)
    return masked_rows


class PolicyEnforcedQueryExecutor:
    """Wrapper around QueryExecutor / ExternalQueryExecutor enforcing RLS & column masking."""

    def __init__(
        self,
        inner: Any,
        *,
        dialect: str,
        rls_rules: list[RlsRule] | None = None,
        mask_rules: list[MaskRule] | None = None,
    ) -> None:
        self._inner = inner
        self._dialect = dialect
        self._rls_rules = list(rls_rules or [])
        self._mask_rules = list(mask_rules or [])

    async def probe_similar_values(self, *args: Any, **kwargs: Any) -> list[str]:
        if callable(getattr(self._inner, "probe_similar_values", None)):
            return await self._inner.probe_similar_values(*args, **kwargs)
        return []

    async def explain(self, sql: str) -> None:
        rewritten = (
            apply_rls_to_sql(sql, dialect=self._dialect, rules=self._rls_rules)
            if self._rls_rules
            else sql
        )
        await self._inner.explain(rewritten)

    async def execute(
        self, sql: str, *, effective_limit: int, check_truncation: bool
    ) -> dict[str, Any]:
        rewritten = (
            apply_rls_to_sql(sql, dialect=self._dialect, rules=self._rls_rules)
            if self._rls_rules
            else sql
        )
        result = await self._inner.execute(
            rewritten,
            effective_limit=effective_limit,
            check_truncation=check_truncation,
        )
        if self._mask_rules and result.get("rows"):
            ref_tables, extra_strats = resolve_sql_mask_targets(
                rewritten,
                dialect=self._dialect,
                rules=self._mask_rules,
            )
            result = {
                **result,
                "rows": apply_column_masking(
                    list(result.get("columns") or []),
                    list(result.get("rows") or []),
                    self._mask_rules,
                    referenced_tables=ref_tables or None,
                    extra_col_strategies=extra_strats or None,
                ),
            }
        return result


def policy_applies_to_user(
    policy: KbAccessPolicyModel,
    *,
    user_id: str | None,
    user_role: str = "user",
    user_department_ids: set[str] | frozenset[str] | None = None,
) -> bool:
    """Return True when an enabled access policy matches the given user."""
    if not policy.is_enabled:
        return False
    ttype = (policy.target_type or "all_users").strip().lower()
    tid = (policy.target_id or "").strip()
    if ttype == "all_users":
        return True
    if ttype == "role":
        return tid.lower() == (user_role or "user").lower()
    if ttype == "department":
        return bool(tid and tid in (user_department_ids or frozenset()))
    if ttype == "user":
        return bool(user_id and tid == user_id)
    return False


async def load_user_kb_policies(
    session: Any,
    kb_id: str,
    *,
    user_id: str | None,
    is_admin: bool = False,
    user_department_ids: list[str] | set[str] | frozenset[str] | None = None,
) -> tuple[list[RlsRule], list[MaskRule]]:
    """Load applicable RLS & column-masking rules for a user on a KB (admins bypass)."""
    if is_admin:
        return [], []
    dept_set = frozenset(user_department_ids or ())
    try:
        rows = (
            await session.execute(
                select(KbAccessPolicyModel).where(
                    KbAccessPolicyModel.knowledge_base_id == kb_id,
                    KbAccessPolicyModel.is_enabled.is_(True),
                )
            )
        ).scalars().all()
    except Exception:
        return [], []

    rls_rules: list[RlsRule] = []
    mask_rules: list[MaskRule] = []
    for row in rows:
        if not policy_applies_to_user(
            row,
            user_id=user_id,
            user_role="user",
            user_department_ids=dept_set,
        ):
            continue
        if row.policy_type == "rls":
            vals = tuple(str(v) for v in (row.allowed_values_json or []) if str(v).strip())
            rls_rules.append(
                RlsRule(
                    table_name=row.table_name or "",
                    column_name=row.column_name,
                    allowed_values=vals,
                )
            )
        elif row.policy_type == "mask":
            mask_rules.append(
                MaskRule(
                    table_name=row.table_name or "",
                    column_name=row.column_name,
                    strategy=row.mask_strategy or "redact",
                )
            )
    return rls_rules, mask_rules
