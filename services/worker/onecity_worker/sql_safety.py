"""Read-only SQL validator (specs/06 SQL contract, T09). Runs before any Athena submission.

Parses the logical SQL with pinned sqlglot (Trino-compatible logical dialect), then enforces:
single SELECT/CTE statement, no DML/DDL/COPY/UNLOAD/PRAGMA/INSTALL/LOAD/SET/USE, no external URIs or file
table functions, whitelisted canonical tables in the frozen release only, known columns, only graph joins
from the relationship map, no condition-less (cross) joins, an approved function list, and an outer LIMIT
of at most `max_rows`. Named parameters (:M1, :M0) are bound as typed literals in the AST.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlglot
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.hashing import sha256_text
from sqlglot import exp
from sqlglot.errors import ParseError

from onecity_worker.discovery.base import SchemaCatalog

LOGICAL_DIALECT = "trino"
CATALOG = "awsdatacatalog"
PARAM_RE = re.compile(r"^\d{4}-\d{2}$")
URI_RE = re.compile(r"(?i)^\s*(s3a?|https?|file|gs|hdfs|ftp)://|^\s*/")

# Undirected relationship map (specs/05 relationship targets). Each pair: (table.col, table.col).
JOIN_GRAPH: frozenset[frozenset[str]] = frozenset(
    frozenset(p)
    for p in [
        ("fact_od.origin_code", "dim_node.node_code"),
        ("fact_od.destination_code", "dim_node.node_code"),
        ("fact_od.mode", "dim_node.mode"),
        ("fact_node.node_code", "dim_node.node_code"),
        ("fact_node.mode", "dim_node.mode"),
        ("dim_node.area_id", "dim_area.area_id"),
        ("fact_od.year_month", "dim_calendar.year_month"),
        ("fact_od.day_type", "dim_calendar.day_type"),
        ("fact_node.year_month", "dim_calendar.year_month"),
        ("fact_node.day_type", "dim_calendar.day_type"),
        ("dim_station_alias.node_code", "dim_node.node_code"),
    ]
)

FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    t
    for t in (
        getattr(exp, n, None)
        for n in (
            "Insert",
            "Update",
            "Delete",
            "Merge",
            "Create",
            "Drop",
            "Alter",
            "AlterColumn",
            "Command",
            "Copy",
            "Use",
            "Set",
            "SetItem",
            "Pragma",
            "LoadData",
            "Transaction",
            "Commit",
            "Rollback",
            "Grant",
            "Describe",
            "Show",
            "Into",
            "Cache",
            "Uncache",
            "Refresh",
            "Analyze",
            "Install",
            "Attach",
            "Detach",
            "Export",
            "Unload",
            "TruncateTable",
            "Summarize",
        )
    )
    if t is not None
)

ALLOWED_FUNCS: frozenset[str] = frozenset(
    {
        "sum",
        "count",
        "avg",
        "min",
        "max",
        "round",
        "cast",
        "trycast",
        "coalesce",
        "nullif",
        "abs",
        "lower",
        "upper",
        "trim",
        "concat",
        "dpipe",
        "substring",
        "length",
        "if",
        "case",
        "rownumber",
        "rank",
        "denserank",
        "floor",
        "ceil",
        "greatest",
        "least",
        "div",
        "safedivide",
        "countif",
        "sign",
    }
)


@dataclass
class ValidatedSql:
    logical_sql: str
    bound_sql: str  # logical dialect, parameters bound, tables fully qualified
    tables: list[str]
    logical_sql_hash: str
    limit_injected: bool
    fetch_limit: int
    parameters: dict[str, str] = field(default_factory=dict)

    def render(self, dialect: str) -> str:
        return sqlglot.transpile(self.bound_sql, read=LOGICAL_DIALECT, write=dialect)[0]


def _reject(msg: str) -> OneCityError:
    return OneCityError(ErrorCode.SQL_REJECTED, msg, http_status=422)


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return node.key.lower().replace("_", "")


class SqlValidator:
    def __init__(
        self,
        schema: SchemaCatalog,
        *,
        max_rows: int = 1000,
        enforce_limit: bool = True,
        allowed_parameters: dict[str, str] | None = None,
    ):
        self.schema = schema
        self.max_rows = max_rows
        self.enforce_limit = enforce_limit
        self.allowed_parameters = allowed_parameters or {}

    def validate(self, sql: str, parameters: dict[str, str] | None = None) -> ValidatedSql:
        if not isinstance(sql, str) or not sql.strip():
            raise _reject("empty SQL")
        if len(sql) > 20000:
            raise _reject("SQL too long")
        try:
            statements = [s for s in sqlglot.parse(sql, read=LOGICAL_DIALECT) if s is not None]
        except ParseError as e:
            raise _reject(f"SQL does not parse: {str(e).splitlines()[0][:200]}") from e
        if len(statements) != 1:
            raise _reject("exactly one statement is allowed")
        tree = statements[0]
        if not isinstance(tree, exp.Query):
            raise _reject(f"only SELECT queries are allowed, got {tree.key.upper()}")
        for node in tree.walk():
            if isinstance(node, FORBIDDEN_NODES):
                raise _reject(f"forbidden statement element {node.key.upper()}")
        self._check_literals(tree)
        cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        alias_map = self._check_tables(tree, cte_names)
        self._check_functions(tree)
        self._check_joins(tree, alias_map, cte_names)
        self._check_columns(tree, alias_map, cte_names)
        bound_params = self._bind_parameters(tree, parameters or {})
        limit_injected, fetch_limit = self._apply_limit(tree)
        self._qualify(tree, cte_names)
        bound_sql = tree.sql(dialect=LOGICAL_DIALECT)
        return ValidatedSql(
            logical_sql=sql,
            bound_sql=bound_sql,
            tables=sorted(set(alias_map.values()) - cte_names),
            logical_sql_hash=sha256_text(sql),
            limit_injected=limit_injected,
            fetch_limit=fetch_limit,
            parameters=bound_params,
        )

    # ---------------------------------------------------------------------------------------------------
    def _check_literals(self, tree: exp.Expression) -> None:
        for lit in tree.find_all(exp.Literal):
            if lit.is_string and URI_RE.search(lit.this or ""):
                raise _reject("external locations / URIs are not allowed")

    def _check_tables(self, tree: exp.Expression, cte_names: set[str]) -> dict[str, str]:
        alias_map: dict[str, str] = {}
        for table in tree.find_all(exp.Table):
            if isinstance(table.this, exp.Func) or not isinstance(table.this, exp.Identifier):
                raise _reject("table functions are not allowed")
            name = table.name.lower()
            db = (table.db or "").lower()
            catalog = (table.catalog or "").lower()
            if name in cte_names and not db:
                alias_map[(table.alias_or_name or name).lower()] = name
                continue
            if catalog and catalog != CATALOG:
                raise _reject(f"catalog {catalog} is not allowed")
            if db and db != self.schema.database.lower():
                raise _reject(f"database {db} is outside the frozen release")
            if name not in self.schema.tables:
                raise _reject(f"table {name} is not a whitelisted release table")
            alias_map[(table.alias_or_name or name).lower()] = name
        if not alias_map:
            raise _reject("query must read at least one release table")
        return alias_map

    def _check_functions(self, tree: exp.Expression) -> None:
        for fn in tree.find_all(exp.Func):
            if isinstance(
                fn,
                exp.Case
                | exp.Cast
                | exp.TryCast
                | exp.Window
                | exp.Binary
                | exp.Unary
                | exp.Connector
                | exp.Predicate,
            ):
                continue
            name = _func_name(fn)
            if name not in ALLOWED_FUNCS:
                raise _reject(f"function {name} is not approved")

    def _check_joins(self, tree: exp.Expression, alias_map: dict[str, str], cte_names: set[str]) -> None:
        for join in tree.find_all(exp.Join):
            on = join.args.get("on")
            using = join.args.get("using")
            if (join.kind or "").upper() == "CROSS" or (on is None and not using):
                raise _reject("cross joins / joins without a condition are not allowed")
            if using:
                raise _reject("JOIN USING is not allowed; use explicit ON conditions")
            eqs = list(on.find_all(exp.EQ))
            if not eqs or any(isinstance(n, exp.Or) for n in on.walk()):
                raise _reject("join conditions must be equalities on relationship keys")
            for eq in eqs:
                left, right = eq.left, eq.right
                if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                    continue  # filter predicate inside ON, e.g. o.mode = 'TRAIN'
                lt = alias_map.get((left.table or "").lower())
                rt = alias_map.get((right.table or "").lower())
                if lt is None or rt is None:
                    raise _reject("join columns must be qualified with a table alias")
                if lt in cte_names or rt in cte_names:
                    continue
                pair = frozenset({f"{lt}.{left.name.lower()}", f"{rt}.{right.name.lower()}"})
                if pair not in JOIN_GRAPH:
                    raise _reject(f"join {' = '.join(sorted(pair))} is not in the relationship map")

    def _check_columns(self, tree: exp.Expression, alias_map: dict[str, str], cte_names: set[str]) -> None:
        known = set()
        for t in set(alias_map.values()) - cte_names:
            known |= self.schema.columns(t)
        aliases = {a.alias.lower() for a in tree.find_all(exp.Alias)}
        cte_cols: set[str] = set()
        for cte in tree.find_all(exp.CTE):
            cte_cols |= {c.alias_or_name.lower() for c in cte.this.selects}
        for col in tree.find_all(exp.Column):
            if isinstance(col.this, exp.Star):
                continue
            name = col.name.lower()
            qual = (col.table or "").lower()
            if qual and qual not in alias_map:
                raise _reject(f"unknown table alias {qual}")
            if qual and alias_map[qual] not in cte_names:
                if name not in self.schema.columns(alias_map[qual]):
                    raise _reject(f"unknown column {qual}.{name}")
            elif name not in known | aliases | cte_cols:
                raise _reject(f"unknown column {name}")

    def _bind_parameters(self, tree: exp.Expression, parameters: dict[str, str]) -> dict[str, str]:
        for k, v in parameters.items():
            if k in self.allowed_parameters and v != self.allowed_parameters[k]:
                raise _reject(f"parameter {k} is bound by the frozen release ({self.allowed_parameters[k]})")
        values = dict(self.allowed_parameters)
        bound: dict[str, str] = {}
        for p in list(tree.find_all(exp.Placeholder)):
            name = str(p.name or "")
            if not name or name not in values:
                raise _reject(f"unknown or unbound parameter :{name}")
            value = values[name]
            if not PARAM_RE.match(value):
                raise _reject(f"parameter {name} must be a YYYY-MM month")
            p.replace(exp.Literal.string(value))
            bound[name] = value
        return bound

    def _apply_limit(self, tree: exp.Expression) -> tuple[bool, int]:
        limit = tree.args.get("limit")
        if limit is not None:
            try:
                n = int(limit.expression.this)
            except (AttributeError, TypeError, ValueError) as e:
                raise _reject("LIMIT must be a literal integer") from e
            if self.enforce_limit and n > self.max_rows:
                raise _reject(f"LIMIT {n} exceeds the {self.max_rows}-row output cap")
            return False, n
        if not self.enforce_limit:
            return False, 0
        # Outer LIMIT only caps returned rows; aggregation is unaffected. +1 detects truncation.
        tree.set("limit", exp.Limit(expression=exp.Literal.number(self.max_rows + 1)))
        return True, self.max_rows + 1

    def _qualify(self, tree: exp.Expression, cte_names: set[str]) -> None:
        for table in tree.find_all(exp.Table):
            if table.name.lower() in cte_names and not table.db:
                continue
            table.set("db", exp.to_identifier(self.schema.database))
            table.set("catalog", exp.to_identifier(CATALOG))
