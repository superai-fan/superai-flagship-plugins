"""Pure-stdlib SuperAI Sheet Office engine (workbook, safe A1 formulas, worktree diff & review).

Clean-room Python 3.12 implementation providing:
- Multi-unit workbook model containing spreadsheet sheets and structured document blocks.
- Zero-eval recursive-descent A1 formula parser and evaluator supporting SUM, AVG/AVERAGE,
  MIN, MAX, COUNT, COUNTA, IF, ROUND, ABS, CONCAT, cell/range/cross-sheet references,
  arithmetic, comparisons, and circular-reference detection.
- Isolated draft worktree snapshots (draft -> ready -> merged | discarded, reopen -> draft).
- Semantic cell-level and document-block diff engine comparing worktrees against trunk.
- Session-end review comments and explicit approval workflow.
- Safe CSV, JSON, and Markdown exporters.
- MCP-style TOOL_SPEC, handle_tool(name, arguments), and CLI main(argv).
"""

from __future__ import annotations

import argparse
import copy
import csv
import io
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-sheet-office"
PLUGIN_VERSION = "1.0.0"

WORKTREE_STATES: tuple[str, ...] = ("draft", "ready", "merged", "discarded")
EXPORT_FORMATS: tuple[str, ...] = ("csv", "json", "markdown")
REVIEW_SEVERITIES: tuple[str, ...] = ("info", "warning", "blocker")

_CELL_REF_RE = re.compile(r"^(?:(?P<sheet>[A-Za-z0-9_\u4e00-\u9fff]+)!)?\$?(?P<col>[A-Z]+)\$?(?P<row>[1-9][0-9]*)$")
_TOKEN_RE = re.compile(
    r"""
    (?P<WS>\s+)
    |(?P<NUM>\d+(?:\.\d+)?)
    |(?P<STR>"(?:[^"]|"")*")
    |(?P<OP><=|>=|<>|!=|[+\-*/^=<>(),:])
    |(?P<REF>(?:[A-Za-z0-9_\u4e00-\u9fff]+!)?\$?[A-Za-z]+\$?[1-9][0-9]*)
    |(?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
    |(?P<BAD>.)
    """,
    re.VERBOSE,
)


class FormulaError(Exception):
    """Structured spreadsheet formula evaluation error."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Token:
    kind: str
    value: str


def col_to_index(col: str) -> int:
    """Convert spreadsheet column letters (A, B, ..., Z, AA) to 1-based index."""
    clean = col.upper().strip()
    if not clean or not clean.isalpha():
        raise ValueError(f"Invalid column label '{col}'.")
    total = 0
    for ch in clean:
        total = total * 26 + (ord(ch) - ord("A") + 1)
    return total


def index_to_col(index: int) -> str:
    """Convert 1-based column index to uppercase column letters."""
    if index < 1:
        raise ValueError("Column index must be >= 1.")
    chars: list[str] = []
    cur = index
    while cur > 0:
        cur, rem = divmod(cur - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def parse_cell_ref(ref: str) -> tuple[str | None, int, int]:
    """Parse an A1 reference (optionally Sheet!A1 or $A$1) into (sheet, col_idx, row_idx)."""
    match = _CELL_REF_RE.match(ref.strip().upper())
    if not match:
        # Preserve original Unicode/case sheet name if present
        raw = ref.strip()
        if "!" in raw:
            sheet_part, cell_part = raw.split("!", 1)
            m2 = _CELL_REF_RE.match(cell_part.upper())
            if m2 and sheet_part:
                return (sheet_part, col_to_index(m2.group("col")), int(m2.group("row")))
        raise FormulaError("#REF!", f"Invalid cell reference '{ref}'.")
    sheet = match.group("sheet")
    if "!" in ref:
        sheet = ref.strip().split("!", 1)[0]
    return (sheet, col_to_index(match.group("col")), int(match.group("row")))


def _normalize_ref_key(ref: str) -> str:
    sheet, col_idx, row_idx = parse_cell_ref(ref)
    cell = f"{index_to_col(col_idx)}{row_idx}"
    return f"{sheet}!{cell}" if sheet else cell


def _expand_range(start_ref: str, end_ref: str, default_sheet: str) -> list[tuple[str, str]]:
    s_sheet, sc, sr = parse_cell_ref(start_ref)
    e_sheet, ec, er = parse_cell_ref(end_ref)
    target_sheet = s_sheet or e_sheet or default_sheet
    c1, c2 = sorted((sc, ec))
    r1, r2 = sorted((sr, er))
    if (c2 - c1 + 1) * (r2 - r1 + 1) > 10000:
        raise FormulaError("#LIMIT!", "Range exceeds 10,000 cells.")
    return [(target_sheet, f"{index_to_col(c)}{r}") for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]


def _tokenize_formula(expr: str) -> list[Token]:
    body = expr.strip()
    if body.startswith("="):
        body = body[1:].strip()
    tokens: list[Token] = []
    for m in _TOKEN_RE.finditer(body):
        kind = m.lastgroup or "BAD"
        val = m.group()
        if kind == "WS":
            continue
        if kind == "BAD":
            raise FormulaError("#SYNTAX!", f"Unexpected character '{val}'.")
        if kind == "STR":
            unquoted = val[1:-1].replace('""', '"')
            tokens.append(Token("STR", unquoted))
        elif kind == "REF":
            tokens.append(Token("REF", val))
        elif kind == "IDENT":
            up = val.upper()
            if up in ("TRUE", "FALSE"):
                tokens.append(Token("BOOL", up))
            else:
                tokens.append(Token("IDENT", up))
        else:
            tokens.append(Token(kind, val))
    return tokens


def _to_number(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if value is None or value == "":
        return 0.0
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError as exc:
            raise FormulaError("#VALUE!", f"Cannot convert '{value}' to number.") from exc
    raise FormulaError("#VALUE!", f"Unsupported numeric operand type {type(value).__name__}.")


def _clean_number(num: float) -> int | float:
    if abs(num - round(num)) < 1e-12:
        return int(round(num))
    return round(num, 10)


class _FormulaParser:
    """Safe recursive-descent parser/evaluator for A1 spreadsheet formulas."""

    def __init__(
        self,
        tokens: list[Token],
        sheet_name: str,
        resolve_cell: Any,
        deps: list[str],
    ) -> None:
        self._tokens = tokens
        self._pos = 0
        self._sheet = sheet_name
        self._resolve = resolve_cell
        self._deps = deps

    def _peek(self, offset: int = 0) -> Token | None:
        idx = self._pos + offset
        return self._tokens[idx] if 0 <= idx < len(self._tokens) else None

    def _consume(self) -> Token:
        tok = self._peek()
        if tok is None:
            raise FormulaError("#SYNTAX!", "Unexpected end of formula.")
        self._pos += 1
        return tok

    def _expect(self, kind: str, value: str | None = None) -> Token:
        tok = self._consume()
        if tok.kind != kind or (value is not None and tok.value != value):
            raise FormulaError("#SYNTAX!", f"Expected {value or kind}, got '{tok.value}'.")
        return tok

    def parse(self) -> Any:
        if not self._tokens:
            return ""
        val = self._parse_comparison()
        if self._peek() is not None:
            raise FormulaError("#SYNTAX!", f"Unexpected token '{self._peek().value}'.")
        return val

    def _parse_comparison(self) -> Any:
        left = self._parse_additive()
        while True:
            tok = self._peek()
            if tok is None or tok.kind != "OP" or tok.value not in ("=", "<>", "!=", "<", "<=", ">", ">="):
                break
            op = self._consume().value
            right = self._parse_additive()
            if isinstance(left, (int, float)) or isinstance(right, (int, float)):
                lv, rv = _to_number(left), _to_number(right)
            else:
                lv, rv = str(left or ""), str(right or "")
            if op == "=":
                left = lv == rv
            elif op in ("<>", "!="):
                left = lv != rv
            elif op == "<":
                left = lv < rv
            elif op == "<=":
                left = lv <= rv
            elif op == ">":
                left = lv > rv
            elif op == ">=":
                left = lv >= rv
        return left

    def _parse_additive(self) -> Any:
        left = self._parse_multiplicative()
        while True:
            tok = self._peek()
            if tok is None or tok.kind != "OP" or tok.value not in ("+", "-"):
                break
            op = self._consume().value
            right = self._parse_multiplicative()
            lv, rv = _to_number(left), _to_number(right)
            left = _clean_number(lv + rv if op == "+" else lv - rv)
        return left

    def _parse_multiplicative(self) -> Any:
        left = self._parse_unary()
        while True:
            tok = self._peek()
            if tok is None or tok.kind != "OP" or tok.value not in ("*", "/"):
                break
            op = self._consume().value
            right = self._parse_unary()
            lv, rv = _to_number(left), _to_number(right)
            if op == "/":
                if rv == 0:
                    raise FormulaError("#DIV/0!", "Division by zero.")
                left = _clean_number(lv / rv)
            else:
                left = _clean_number(lv * rv)
        return left

    def _parse_unary(self) -> Any:
        tok = self._peek()
        if tok is not None and tok.kind == "OP" and tok.value in ("+", "-"):
            op = self._consume().value
            val = _to_number(self._parse_unary())
            return _clean_number(-val if op == "-" else val)
        return self._parse_primary()

    def _parse_arg_values(self, *, flatten_ranges: bool) -> list[Any]:
        args: list[Any] = []
        if self._peek() is not None and self._peek().value == ")":
            return args
        while True:
            t0 = self._peek(0)
            t1 = self._peek(1)
            t2 = self._peek(2)
            if flatten_ranges and t0 and t1 and t2 and t0.kind == "REF" and t1.value == ":" and t2.kind == "REF":
                self._consume()
                self._consume()
                self._consume()
                for target_sheet, cell_ref in _expand_range(t0.value, t2.value, self._sheet):
                    key = f"{target_sheet}!{cell_ref}"
                    if key not in self._deps:
                        self._deps.append(key)
                    args.append(self._resolve(target_sheet, cell_ref))
            else:
                args.append(self._parse_comparison())
            nxt = self._peek()
            if nxt is not None and nxt.value == ",":
                self._consume()
                continue
            break
        return args

    def _call_function(self, name: str) -> Any:
        self._expect("OP", "(")
        if name == "IF":
            raw_args = self._parse_arg_values(flatten_ranges=False)
            self._expect("OP", ")")
            if len(raw_args) < 2 or len(raw_args) > 3:
                raise FormulaError("#VALUE!", "IF expects 2 or 3 arguments.")
            cond = bool(raw_args[0])
            if cond:
                return raw_args[1]
            return raw_args[2] if len(raw_args) == 3 else False

        args = self._parse_arg_values(flatten_ranges=True)
        self._expect("OP", ")")

        if name == "SUM":
            total = 0.0
            for item in args:
                if item is None or item == "" or isinstance(item, bool):
                    continue
                if isinstance(item, (int, float)):
                    total += float(item)
                elif isinstance(item, str):
                    try:
                        total += float(item)
                    except ValueError:
                        continue
            return _clean_number(total)
        if name in ("AVG", "AVERAGE"):
            nums = [float(x) for x in args if isinstance(x, (int, float)) and not isinstance(x, bool)]
            if not nums:
                raise FormulaError("#DIV/0!", "No numeric values for AVG.")
            return _clean_number(sum(nums) / len(nums))
        if name == "MIN":
            nums = [float(x) for x in args if isinstance(x, (int, float)) and not isinstance(x, bool)]
            return _clean_number(min(nums)) if nums else 0
        if name == "MAX":
            nums = [float(x) for x in args if isinstance(x, (int, float)) and not isinstance(x, bool)]
            return _clean_number(max(nums)) if nums else 0
        if name == "COUNT":
            return sum(1 for x in args if isinstance(x, (int, float)) and not isinstance(x, bool))
        if name == "COUNTA":
            return sum(1 for x in args if x is not None and x != "")
        if name == "ABS":
            if len(args) != 1:
                raise FormulaError("#VALUE!", "ABS expects 1 argument.")
            return _clean_number(abs(_to_number(args[0])))
        if name == "ROUND":
            if len(args) not in (1, 2):
                raise FormulaError("#VALUE!", "ROUND expects 1 or 2 arguments.")
            digits = int(_to_number(args[1])) if len(args) == 2 else 0
            return _clean_number(round(_to_number(args[0]), digits))
        if name == "CONCAT":
            return "".join("" if x is None else str(x) for x in args)
        raise FormulaError("#NAME?", f"Unknown function '{name}'.")

    def _parse_primary(self) -> Any:
        tok = self._peek()
        if tok is None:
            raise FormulaError("#SYNTAX!", "Unexpected end of formula.")
        if tok.kind == "NUM":
            self._consume()
            return _clean_number(float(tok.value))
        if tok.kind == "STR":
            self._consume()
            return tok.value
        if tok.kind == "BOOL":
            self._consume()
            return tok.value == "TRUE"
        if tok.kind == "OP" and tok.value == "(":
            self._consume()
            val = self._parse_comparison()
            self._expect("OP", ")")
            return val
        if tok.kind == "IDENT":
            fn = self._consume().value
            if self._peek() is not None and self._peek().value == "(":
                return self._call_function(fn)
            raise FormulaError("#NAME?", f"Unknown identifier '{fn}'.")
        if tok.kind == "REF":
            ref_tok = self._consume().value
            sheet_part, col_idx, row_idx = parse_cell_ref(ref_tok)
            target_sheet = sheet_part or self._sheet
            cell_key = f"{index_to_col(col_idx)}{row_idx}"
            dep_key = f"{target_sheet}!{cell_key}"
            if dep_key not in self._deps:
                self._deps.append(dep_key)
            return self._resolve(target_sheet, cell_key)
        raise FormulaError("#SYNTAX!", f"Unexpected token '{tok.value}'.")


def _default_workbook() -> dict[str, Any]:
    return {
        "title": "Q4 Budget & Ops",
        "title_zh": "季度预算与运营看板",
        "version": 1,
        "sheets": {
            "Budget": {
                "title_zh": "预算明细",
                "cells": {
                    "A1": "Item",
                    "B1": "Planned",
                    "C1": "Actual",
                    "D1": "Variance",
                    "E1": "Status",
                    "A2": "Compute",
                    "B2": 12000,
                    "C2": 11400,
                    "D2": "=C2-B2",
                    "E2": '=IF(C2>B2,"Over","OK")',
                    "A3": "Storage",
                    "B3": 4500,
                    "C3": 4800,
                    "D3": "=C3-B3",
                    "E3": '=IF(C3>B3,"Over","OK")',
                    "A4": "Tooling",
                    "B4": 3200,
                    "C4": 2950,
                    "D4": "=C4-B4",
                    "E4": '=IF(C4>B4,"Over","OK")',
                    "A5": "Design",
                    "B5": 2800,
                    "C5": 2800,
                    "D5": "=C5-B5",
                    "E5": '=IF(C5>B5,"Over","OK")',
                    "A6": "Total",
                    "B6": "=SUM(B2:B5)",
                    "C6": "=SUM(C2:C5)",
                    "D6": "=SUM(D2:D5)",
                    "E6": '=IF(D6>0,"Review","Balanced")',
                    "A7": "Average",
                    "B7": "=AVG(B2:B5)",
                    "C7": "=AVG(C2:C5)",
                    "D7": "=MIN(D2:D5)",
                    "E7": "=MAX(D2:D5)",
                    "A8": "Count",
                    "B8": "=COUNT(B2:B5)",
                    "C8": "=COUNT(C2:C5)",
                    "D8": "",
                    "E8": "",
                },
            },
            "Summary": {
                "title_zh": "指标汇总",
                "cells": {
                    "A1": "Metric",
                    "B1": "Value",
                    "A2": "Total Planned",
                    "B2": "=Budget!B6",
                    "A3": "Total Actual",
                    "B3": "=Budget!C6",
                    "A4": "Net Variance",
                    "B4": "=Budget!D6",
                    "A5": "Savings Rate",
                    "B5": "=ROUND((Budget!B6-Budget!C6)/Budget!B6*100,2)",
                },
            },
        },
        "docs": {
            "WeeklyBrief": {
                "title_zh": "周报摘要",
                "blocks": [
                    {"id": "b1", "type": "heading", "text": "Q4 Budget & Ops Summary"},
                    {"id": "b2", "type": "paragraph", "text": "Compute and Tooling remained under plan; Storage exceeded allocation by 300 due to archive snapshots."},
                    {"id": "b3", "type": "bullet", "text": "Action: confirm snapshot retention policy before merging draft adjustments."},
                ],
            }
        },
    }


class SheetOfficeEngine:
    """Collaborative workbook engine with safe formulas, worktrees, diffs, and review."""

    def __init__(self, workbook: dict[str, Any] | None = None, state_path: Path | None = None) -> None:
        self._trunk: dict[str, Any] = copy.deepcopy(workbook) if workbook is not None else _default_workbook()
        self._worktrees: dict[str, dict[str, Any]] = {}
        self._comments: list[dict[str, Any]] = []
        self._turn_events: list[dict[str, Any]] = []
        self._seq = 0
        self._state_path = state_path
        if self._state_path and self._state_path.exists():
            self._load_state()
        else:
            # Seed one realistic draft worktree so diff/review flows work out of the box
            wt = self.create_worktree(name="q4-storage-fix")
            self.edit_cells(wt["worktree_id"], "Budget", {"C3": 4300, "B4": 3500})

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:03d}"

    def _load_state(self) -> None:
        if not self._state_path:
            return
        data = json.loads(self._state_path.read_text(encoding="utf-8"))
        if isinstance(data.get("trunk"), dict):
            self._trunk = data["trunk"]
        if isinstance(data.get("worktrees"), dict):
            self._worktrees = data["worktrees"]
        if isinstance(data.get("comments"), list):
            self._comments = data["comments"]
        if isinstance(data.get("seq"), int):
            self._seq = data["seq"]

    def _save_state(self) -> None:
        if not self._state_path:
            return
        payload = {
            "updated_at": self._now_iso(),
            "seq": self._seq,
            "trunk": self._trunk,
            "worktrees": self._worktrees,
            "comments": self._comments,
        }
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _get_snapshot(self, scope: str = "trunk") -> dict[str, Any]:
        if scope in ("", "trunk"):
            return self._trunk
        wt = self._worktrees.get(scope)
        if wt is None:
            raise KeyError(f"Worktree '{scope}' not found.")
        return wt["snapshot"]

    def evaluate_workbook_cell(
        self,
        snapshot: dict[str, Any],
        sheet_name: str,
        cell_ref: str,
        *,
        _stack: set[str] | None = None,
        _cache: dict[str, tuple[Any, list[str], str | None]] | None = None,
    ) -> tuple[Any, list[str], str | None]:
        """Evaluate a cell safely; returns (value, dependencies, error_code)."""
        sheets = snapshot.get("sheets", {})
        if sheet_name not in sheets:
            return (None, [], "#REF!")
        norm_ref = cell_ref.strip().upper().replace("$", "")
        full_key = f"{sheet_name}!{norm_ref}"
        cache = _cache if _cache is not None else {}
        if full_key in cache:
            return cache[full_key]
        stack = _stack if _stack is not None else set()
        if full_key in stack:
            return ("#CYCLE!", [], "#CYCLE!")
        raw = sheets[sheet_name].get("cells", {}).get(norm_ref, "")
        if not (isinstance(raw, str) and raw.startswith("=")):
            result = (raw, [], None)
            cache[full_key] = result
            return result

        deps: list[str] = []
        stack.add(full_key)
        try:
            tokens = _tokenize_formula(raw)

            def _resolve(target_sheet: str, target_ref: str) -> Any:
                val, _d, err = self.evaluate_workbook_cell(
                    snapshot,
                    target_sheet,
                    target_ref,
                    _stack=stack,
                    _cache=cache,
                )
                if err:
                    raise FormulaError(err, f"Error in {target_sheet}!{target_ref}")
                return val

            parser = _FormulaParser(tokens, sheet_name, _resolve, deps)
            val = parser.parse()
            result = (val, deps, None)
        except FormulaError as exc:
            result = (exc.code, deps, exc.code)
        finally:
            stack.discard(full_key)
        cache[full_key] = result
        return result

    def evaluate_formula(
        self,
        formula: str,
        *,
        sheet: str = "Budget",
        scope: str = "trunk",
        extra_cells: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Safely evaluate an ad-hoc A1 formula against a workbook scope."""
        snapshot = copy.deepcopy(self._get_snapshot(scope))
        if extra_cells:
            target = snapshot.setdefault("sheets", {}).setdefault(sheet, {"title_zh": sheet, "cells": {}})
            for ref, val in extra_cells.items():
                _, col_idx, row_idx = parse_cell_ref(ref)
                target["cells"][f"{index_to_col(col_idx)}{row_idx}"] = val
        deps: list[str] = []
        try:
            tokens = _tokenize_formula(formula)

            def _resolve(target_sheet: str, target_ref: str) -> Any:
                val, _d, err = self.evaluate_workbook_cell(snapshot, target_sheet, target_ref)
                if err:
                    raise FormulaError(err, f"Error in {target_sheet}!{target_ref}")
                return val

            value = _FormulaParser(tokens, sheet, _resolve, deps).parse()
            return {"ok": True, "formula": formula, "sheet": sheet, "scope": scope, "value": value, "dependencies": deps, "error": None}
        except FormulaError as exc:
            return {"ok": False, "formula": formula, "sheet": sheet, "scope": scope, "value": exc.code, "dependencies": deps, "error": exc.code}

    def inspect_workbook(self, scope: str = "trunk", sheet: str | None = None) -> dict[str, Any]:
        """Inspect evaluated sheets, formulas, docs, and active worktrees."""
        snapshot = self._get_snapshot(scope)
        cache: dict[str, tuple[Any, list[str], str | None]] = {}
        sheets_out: dict[str, Any] = {}
        for sname, sdata in snapshot.get("sheets", {}).items():
            if sheet and sname != sheet:
                continue
            cells_out: dict[str, Any] = {}
            for ref, raw in sorted(sdata.get("cells", {}).items()):
                val, deps, err = self.evaluate_workbook_cell(snapshot, sname, ref, _cache=cache)
                cells_out[ref] = {"raw": raw, "value": val, "dependencies": deps, "error": err}
            sheets_out[sname] = {"title_zh": sdata.get("title_zh", sname), "cells": cells_out}
        return {
            "scope": scope,
            "title": snapshot.get("title", ""),
            "title_zh": snapshot.get("title_zh", ""),
            "version": snapshot.get("version", 1),
            "sheets": sheets_out,
            "docs": copy.deepcopy(snapshot.get("docs", {})),
            "worktrees": [
                {"id": wid, "name": w["name"], "state": w["state"], "base_version": w["base_version"], "revisions": w["revisions"]}
                for wid, w in self._worktrees.items()
            ],
            "open_comments": sum(1 for c in self._comments if not c["resolved"]),
        }

    def create_worktree(self, name: str) -> dict[str, Any]:
        """Create an isolated draft worktree forked from trunk."""
        clean = name.strip() or f"draft-{self._seq + 1}"
        wid = self._next_id("wt")
        self._worktrees[wid] = {
            "id": wid,
            "name": clean,
            "state": "draft",
            "base_version": self._trunk.get("version", 1),
            "revisions": 0,
            "created_at": self._now_iso(),
            "updated_at": self._now_iso(),
            "snapshot": copy.deepcopy(self._trunk),
        }
        self._turn_events.append({"kind": "lifecycle", "action": "create", "worktree_id": wid, "at": self._now_iso()})
        self._save_state()
        return {"ok": True, "worktree_id": wid, "name": clean, "state": "draft", "base_version": self._trunk.get("version", 1)}

    def manage_worktree(self, action: str, worktree_id: str = "", name: str = "", confirm: bool = False) -> dict[str, Any]:
        """Manage isolated draft worktrees: list, create, ready, reopen, merge, discard."""
        if action == "list":
            return {
                "ok": True,
                "trunk_version": self._trunk.get("version", 1),
                "worktrees": [
                    {
                        "id": wid,
                        "name": w["name"],
                        "state": w["state"],
                        "base_version": w["base_version"],
                        "revisions": w["revisions"],
                        "updated_at": w["updated_at"],
                    }
                    for wid, w in self._worktrees.items()
                ],
            }
        if action == "create":
            return self.create_worktree(name or "draft")

        wt = self._worktrees.get(worktree_id)
        if wt is None:
            raise KeyError(f"Worktree '{worktree_id}' not found.")
        cur = wt["state"]

        if action == "ready":
            if cur != "draft":
                return {"ok": False, "error": f"cannot_ready_from_{cur}"}
            wt["state"] = "ready"
        elif action == "reopen":
            if cur != "ready":
                return {"ok": False, "error": f"cannot_reopen_from_{cur}"}
            wt["state"] = "draft"
        elif action == "merge":
            if cur not in ("draft", "ready"):
                return {"ok": False, "error": f"cannot_merge_from_{cur}"}
            if not confirm:
                return {"ok": False, "error": "approval_required"}
            self._trunk = copy.deepcopy(wt["snapshot"])
            self._trunk["version"] = int(self._trunk.get("version", 1)) + 1
            wt["state"] = "merged"
        elif action == "discard":
            if cur not in ("draft", "ready"):
                return {"ok": False, "error": f"cannot_discard_from_{cur}"}
            if not confirm:
                return {"ok": False, "error": "approval_required"}
            wt["state"] = "discarded"
        else:
            raise ValueError(f"Unsupported worktree action '{action}'.")

        wt["updated_at"] = self._now_iso()
        self._turn_events.append({"kind": "lifecycle", "action": action, "worktree_id": worktree_id, "at": self._now_iso()})
        self._save_state()
        return {"ok": True, "worktree_id": worktree_id, "from_state": cur, "state": wt["state"], "trunk_version": self._trunk["version"]}

    def edit_cells(self, worktree_id: str, sheet: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Edit cells inside an editable draft worktree and recalculate values."""
        wt = self._worktrees.get(worktree_id)
        if wt is None:
            raise KeyError(f"Worktree '{worktree_id}' not found.")
        if wt["state"] != "draft":
            return {"ok": False, "error": f"worktree_not_editable_in_{wt['state']}"}
        target_sheet = wt["snapshot"].setdefault("sheets", {}).setdefault(sheet, {"title_zh": sheet, "cells": {}})
        changed: dict[str, Any] = {}
        for ref, val in updates.items():
            _, col_idx, row_idx = parse_cell_ref(ref)
            key = f"{index_to_col(col_idx)}{row_idx}"
            if val is None:
                target_sheet["cells"].pop(key, None)
            else:
                target_sheet["cells"][key] = val
            changed[key] = val
        wt["revisions"] += 1
        wt["updated_at"] = self._now_iso()
        cache: dict[str, tuple[Any, list[str], str | None]] = {}
        evaluated = {}
        for ref in sorted(target_sheet["cells"]):
            val, _deps, err = self.evaluate_workbook_cell(wt["snapshot"], sheet, ref, _cache=cache)
            evaluated[ref] = {"value": val, "error": err}
        self._turn_events.append({"kind": "write", "worktree_id": worktree_id, "sheet": sheet, "count": len(changed), "at": self._now_iso()})
        self._save_state()
        return {"ok": True, "worktree_id": worktree_id, "sheet": sheet, "changed": changed, "revisions": wt["revisions"], "evaluated": evaluated}

    def diff_worktree(self, worktree_id: str, compare_against: str = "trunk") -> dict[str, Any]:
        """Compute semantic cell-level and doc-block diff between two scopes."""
        base_snap = self._get_snapshot(compare_against)
        head_snap = self._get_snapshot(worktree_id)
        sheet_names = sorted(set(base_snap.get("sheets", {})) | set(head_snap.get("sheets", {})))
        base_cache: dict[str, tuple[Any, list[str], str | None]] = {}
        head_cache: dict[str, tuple[Any, list[str], str | None]] = {}
        diffs: list[dict[str, Any]] = []
        counts = {"added": 0, "modified": 0, "removed": 0}

        for sname in sheet_names:
            b_cells = base_snap.get("sheets", {}).get(sname, {}).get("cells", {})
            h_cells = head_snap.get("sheets", {}).get(sname, {}).get("cells", {})
            for ref in sorted(set(b_cells) | set(h_cells)):
                b_raw = b_cells.get(ref)
                h_raw = h_cells.get(ref)
                b_val = self.evaluate_workbook_cell(base_snap, sname, ref, _cache=base_cache)[0] if ref in b_cells else None
                h_val = self.evaluate_workbook_cell(head_snap, sname, ref, _cache=head_cache)[0] if ref in h_cells else None
                if ref not in b_cells:
                    kind = "added"
                elif ref not in h_cells:
                    kind = "removed"
                elif b_raw != h_raw or b_val != h_val:
                    kind = "modified"
                else:
                    continue
                counts[kind] += 1
                diffs.append({
                    "sheet": sname,
                    "cell": ref,
                    "change": kind,
                    "before_raw": b_raw,
                    "after_raw": h_raw,
                    "before_value": b_val,
                    "after_value": h_val,
                })

        return {
            "ok": True,
            "base": compare_against,
            "target": worktree_id,
            "summary": counts,
            "total_changes": len(diffs),
            "changes": diffs,
        }

    def add_comment(self, sheet: str, cell_ref: str, body: str, author: str = "reviewer", severity: str = "info") -> dict[str, Any]:
        """Anchor a review comment to a sheet cell."""
        if severity not in REVIEW_SEVERITIES:
            raise ValueError(f"Unsupported severity '{severity}'.")
        if not body.strip():
            raise ValueError("Comment body cannot be empty.")
        _, col_idx, row_idx = parse_cell_ref(cell_ref)
        cid = self._next_id("cmt")
        item = {
            "id": cid,
            "sheet": sheet,
            "cell": f"{index_to_col(col_idx)}{row_idx}",
            "body": body.strip(),
            "author": author.strip() or "reviewer",
            "severity": severity,
            "resolved": False,
            "created_at": self._now_iso(),
        }
        self._comments.append(item)
        self._save_state()
        return {"ok": True, "comment": item}

    def resolve_comment(self, comment_id: str) -> dict[str, Any]:
        """Mark an anchored review comment resolved."""
        for item in self._comments:
            if item["id"] == comment_id:
                item["resolved"] = True
                self._save_state()
                return {"ok": True, "comment": item}
        raise KeyError(f"Comment '{comment_id}' not found.")

    def export_sheet(self, fmt: str, sheet: str = "Budget", scope: str = "trunk") -> dict[str, Any]:
        """Export an evaluated sheet as csv, json, or markdown."""
        if fmt not in EXPORT_FORMATS:
            raise ValueError(f"Unsupported export format '{fmt}'. Expected one of: {', '.join(EXPORT_FORMATS)}")
        snapshot = self._get_snapshot(scope)
        if sheet not in snapshot.get("sheets", {}):
            raise KeyError(f"Sheet '{sheet}' not found.")
        cells = snapshot["sheets"][sheet].get("cells", {})
        if not cells:
            return {"ok": True, "format": fmt, "sheet": sheet, "scope": scope, "content": ""}
        coords = [parse_cell_ref(ref) for ref in cells]
        max_col = max(c for _, c, _ in coords)
        max_row = max(r for _, _, r in coords)
        cache: dict[str, tuple[Any, list[str], str | None]] = {}
        rows: list[list[str]] = []
        for r in range(1, max_row + 1):
            row_vals: list[str] = []
            for c in range(1, max_col + 1):
                ref = f"{index_to_col(c)}{r}"
                val = self.evaluate_workbook_cell(snapshot, sheet, ref, _cache=cache)[0] if ref in cells else ""
                row_vals.append("" if val is None else str(val))
            rows.append(row_vals)

        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerows(rows)
            content = buf.getvalue()
        elif fmt == "json":
            headers = rows[0] if rows else []
            records = [
                {headers[i] or f"col_{i + 1}": rows[r][i] for i in range(len(headers))}
                for r in range(1, len(rows))
            ]
            content = json.dumps({"sheet": sheet, "scope": scope, "rows": records}, ensure_ascii=False, indent=2)
        else:
            header = "| " + " | ".join(rows[0]) + " |"
            sep = "| " + " | ".join("---" for _ in rows[0]) + " |"
            body_lines = ["| " + " | ".join(r) + " |" for r in rows[1:]]
            content = "\n".join([header, sep, *body_lines])

        return {"ok": True, "format": fmt, "sheet": sheet, "scope": scope, "row_count": len(rows), "content": content}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "office_inspect_workbook",
        "description": "Inspect sheets, evaluated values, formulas, docs, and worktrees for trunk or a draft worktree.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "default": "trunk"},
                "sheet": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "office_eval_formula",
        "description": "Safely evaluate an A1 formula (SUM, AVG, MIN, MAX, COUNT, IF, arithmetic) without dynamic code execution.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "formula": {"type": "string"},
                "sheet": {"type": "string", "default": "Budget"},
                "scope": {"type": "string", "default": "trunk"},
                "extra_cells": {"type": "object"},
            },
            "required": ["formula"],
            "additionalProperties": False,
        },
    },
    {
        "name": "office_manage_worktree",
        "description": "List, create, mark ready, reopen, merge (approval required), or discard an isolated draft worktree.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "ready", "reopen", "merge", "discard"]},
                "worktree_id": {"type": "string", "default": ""},
                "name": {"type": "string", "default": ""},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "office_edit_cells",
        "description": "Write raw values or formulas to cells inside an editable draft worktree and return recalculated values.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "worktree_id": {"type": "string"},
                "sheet": {"type": "string"},
                "updates": {"type": "object"},
            },
            "required": ["worktree_id", "sheet", "updates"],
            "additionalProperties": False,
        },
    },
    {
        "name": "office_diff_worktree",
        "description": "Compute cell-level semantic diffs (added, modified, removed) between a worktree and trunk or another scope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "worktree_id": {"type": "string"},
                "compare_against": {"type": "string", "default": "trunk"},
            },
            "required": ["worktree_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "office_review_and_export",
        "description": "Manage anchored review comments (add, list, resolve) or export an evaluated sheet as csv, json, or markdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add_comment", "list_comments", "resolve_comment", "export"]},
                "sheet": {"type": "string", "default": "Budget"},
                "scope": {"type": "string", "default": "trunk"},
                "cell_ref": {"type": "string", "default": "A1"},
                "body": {"type": "string", "default": ""},
                "author": {"type": "string", "default": "reviewer"},
                "severity": {"type": "string", "enum": list(REVIEW_SEVERITIES), "default": "info"},
                "comment_id": {"type": "string", "default": ""},
                "format": {"type": "string", "enum": list(EXPORT_FORMATS), "default": "csv"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]

_DEFAULT_ENGINE = SheetOfficeEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the default SheetOfficeEngine."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "office_inspect_workbook":
        return _DEFAULT_ENGINE.inspect_workbook(
            scope=str(args.get("scope", "trunk")),
            sheet=str(args["sheet"]) if args.get("sheet") else None,
        )
    if name == "office_eval_formula":
        extra = args.get("extra_cells")
        return _DEFAULT_ENGINE.evaluate_formula(
            formula=str(args.get("formula", "")),
            sheet=str(args.get("sheet", "Budget")),
            scope=str(args.get("scope", "trunk")),
            extra_cells=dict(extra) if isinstance(extra, dict) else None,
        )
    if name == "office_manage_worktree":
        return _DEFAULT_ENGINE.manage_worktree(
            action=str(args.get("action", "list")),
            worktree_id=str(args.get("worktree_id", "")),
            name=str(args.get("name", "")),
            confirm=bool(args.get("confirm", False)),
        )
    if name == "office_edit_cells":
        updates = args.get("updates")
        if not isinstance(updates, dict):
            raise ValueError("updates must be an object mapping A1 refs to values.")
        return _DEFAULT_ENGINE.edit_cells(
            worktree_id=str(args.get("worktree_id", "")),
            sheet=str(args.get("sheet", "")),
            updates=updates,
        )
    if name == "office_diff_worktree":
        return _DEFAULT_ENGINE.diff_worktree(
            worktree_id=str(args.get("worktree_id", "")),
            compare_against=str(args.get("compare_against", "trunk")),
        )
    if name == "office_review_and_export":
        action = str(args.get("action", "list_comments"))
        if action == "add_comment":
            return _DEFAULT_ENGINE.add_comment(
                sheet=str(args.get("sheet", "Budget")),
                cell_ref=str(args.get("cell_ref", "A1")),
                body=str(args.get("body", "")),
                author=str(args.get("author", "reviewer")),
                severity=str(args.get("severity", "info")),
            )
        if action == "list_comments":
            return {"ok": True, "comments": copy.deepcopy(_DEFAULT_ENGINE._comments)}
        if action == "resolve_comment":
            return _DEFAULT_ENGINE.resolve_comment(str(args.get("comment_id", "")))
        if action == "export":
            return _DEFAULT_ENGINE.export_sheet(
                fmt=str(args.get("format", "csv")),
                sheet=str(args.get("sheet", "Budget")),
                scope=str(args.get("scope", "trunk")),
            )
        raise ValueError(f"Unsupported review/export action '{action}'.")
    raise ValueError(f"Unknown tool '{name}'.")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Sheet Office CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON")
    parser.add_argument("--tool", type=str, default="", help="Tool name to invoke")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not parsed.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        args_obj = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json_args: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if not isinstance(args_obj, dict):
        print(json.dumps({"error": "args_must_be_json_object"}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = handle_tool(parsed.tool, args_obj)
    except (KeyError, ValueError, FormulaError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
