"""Frontend TypeScript/Vue routes must match method, path and owning FastAPI host.

Maintenance (see also docs/FRONTEND_ROUTE_MAP.md and docs/designs/TASK_DSH_ROUND5_FIXES.md):

* Add new endpoint helpers under ``frontend/src/api/**`` using a literal path or a
  template whose ``${...}`` interpolations occupy complete path segments.
* Prefix-only dynamic expressions are intentionally not guessed: either make the
  prefix a local ``const`` the scanner can resolve, or register the call site in
  ``DYNAMIC_CALL_REGISTRY`` with a reason and cleanup plan.
* Keep ``HOST_SPECS`` and ``MODULE_HOST_MAP`` aligned with the real ASGI entrypoints
  and the module-to-host ownership documented in ``docs/FRONTEND_ROUTE_MAP.md``.
  ``infra_ops`` is the standalone ``aether-portal``/infra-ops entry.
* A real contract gap belongs in ``GAP_WHITELIST`` only; every entry carries an
  expiry date and a cleanup plan. Expired entries fail the suite.

The scanner is split into two inventories that share the same assertions:

1. ``explicit_literal``: every string/template literal whose source starts with
   ``/api/v1`` (including the diagnostic templates that append a local path).
2. ``resolved_call``: calls through ``api.*`` / ``fetchWithTimeout`` whose path
   becomes ``/api/v1/...`` after resolving local constants and the client's
   ``API_BASE``. This is supplemental coverage for the repository's existing
   relative-path helpers and never substitutes for the explicit-literal assertions.

Both ``frontend/src/api/**/*.ts`` and ``frontend/src/**/*.vue`` are read.
OpenAPI is generated directly from the seven app objects (no TestClient startup,
no lifespan DB seeding, no HTTP requests, no repository writes).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "frontend" / "src"
API_DIR = SRC_DIR / "api"
API_BASE = "/api/v1"
PARAM_SEGMENT = "{param}"
_PARAM_RE = re.compile(r"\{[^{}/]+\}")


# ---------------------------------------------------------------------------
# Design/source data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HostSpec:
    key: str
    module: str
    entry: str
    maintenance: str


# Real runtime entrypoints, verified against docker-compose.yml,
# deploy/local_subsystems.py, deploy/prod/README.md and each backend module.
# ``backend.infra_ops.main`` is the "aether-portal"/infra-ops host; there is no
# separate ASGI app under backend.service_portal (it only exports a router).
HOST_SPECS: tuple[HostSpec, ...] = (
    HostSpec("main", "backend.main", "app", "旧单体兼容入口；本轮仍纳入第一层并集与模块归属断言"),
    HostSpec("aam_portal", "backend.aam_portal.main", "app", "AAM 统一身份与认证中心独立入口"),
    HostSpec("dev_release_hub", "backend.dev_release_hub.main", "app", "应用与研发交付中心独立入口"),
    HostSpec("release_audit_hub", "backend.release_audit_hub.main", "app", "发布审核与合规中心独立入口"),
    HostSpec(
        "infra_ops",
        "backend.infra_ops.main",
        "create_infra_app",
        "基础设施与运维中心（aether-portal / FRONTEND_ROUTE_MAP 的 infra）；工厂显式传入临时 dist",
    ),
    HostSpec(
        "obs_collab",
        "backend.obs_collab.main",
        "create_obs_collab_app",
        "可观测性与协同中心；工厂显式传入临时 dist",
    ),
    HostSpec(
        "itsm_hub",
        "backend.itsm_hub.main",
        "create_itsm_app",
        "ITSM 服务管理中心（D-89 第六独立宿主，契约测试宿主键 itsm_hub）；工厂显式传入临时 dist",
    ),
)
HOST_KEYS = tuple(spec.key for spec in HOST_SPECS)


# ---------------------------------------------------------------------------
# Lexer (strings, templates with nested ${...}, comments, regex literals)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any
    line: int


@dataclass(frozen=True)
class TemplateExpr:
    tokens: tuple[Token, ...]
    line: int
    text: str


@dataclass(frozen=True)
class VarDecl:
    name: str
    name_idx: int
    init_start: int
    init_end: int
    scope_end: int
    depth: int


_REGEX_PREV_KEYWORDS = {
    "return",
    "case",
    "throw",
    "typeof",
    "instanceof",
    "in",
    "of",
    "yield",
    "await",
    "else",
    "do",
    "void",
    "delete",
    "new",
}
_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
}
_OPERATORS = (
    ">>>=",
    "===",
    "!==",
    "**=",
    "&&=",
    "||=",
    "??=",
    "...",
    "=>",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "??",
    "?.",
    "++",
    "--",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "<<",
    "**",
)


class _Lexer:
    def __init__(self, source: str) -> None:
        self.source = source
        self.length = len(source)
        self.pos = 0
        self.line = 1

    def tokenize(self) -> list[Token]:
        tokens, _ = self._lex_block(stop_on_brace=False)
        return tokens

    def _lex_block(self, *, stop_on_brace: bool) -> tuple[list[Token], bool]:
        tokens: list[Token] = []
        brace_depth = 0
        while self.pos < self.length:
            ch = self.source[self.pos]
            nxt = self.source[self.pos + 1] if self.pos + 1 < self.length else ""
            if ch in " \t\r\n":
                if ch == "\n":
                    self.line += 1
                self.pos += 1
                continue
            if ch == "/" and nxt == "/":
                self._skip_line_comment()
                continue
            if ch == "/" and nxt == "*":
                self._skip_block_comment()
                continue
            if ch in ("'", '"'):
                tokens.append(self._scan_string(ch))
                continue
            if ch == "`":
                tokens.append(self._scan_template())
                continue
            if ch == "/" and self._regex_allowed(tokens[-1] if tokens else None):
                regex_token = self._try_scan_regex()
                if regex_token is not None:
                    tokens.append(regex_token)
                    continue
            if stop_on_brace:
                if ch == "{":
                    brace_depth += 1
                elif ch == "}":
                    if brace_depth == 0:
                        self.pos += 1
                        return tokens, True
                    brace_depth -= 1
            if ch == "_" or ch == "$" or ch.isalpha() or ord(ch) > 127:
                start_line = self.line
                start = self.pos
                self.pos += 1
                while self.pos < self.length:
                    nxt_ch = self.source[self.pos]
                    if nxt_ch == "_" or nxt_ch == "$" or nxt_ch.isalnum() or ord(nxt_ch) > 127:
                        self.pos += 1
                    else:
                        break
                tokens.append(Token("id", self.source[start : self.pos], start_line))
                continue
            if ch.isdigit():
                start_line = self.line
                start = self.pos
                self.pos += 1
                while self.pos < self.length and (self.source[self.pos].isalnum() or self.source[self.pos] in ".xX_"):
                    self.pos += 1
                tokens.append(Token("number", self.source[start : self.pos], start_line))
                continue
            matched_op = None
            for op in _OPERATORS:
                if self.source.startswith(op, self.pos):
                    matched_op = op
                    break
            if matched_op is not None:
                tokens.append(Token("punct", matched_op, self.line))
                self.pos += len(matched_op)
                continue
            tokens.append(Token("punct", ch, self.line))
            self.pos += 1
        return tokens, False

    def _skip_line_comment(self) -> None:
        self.pos += 2
        while self.pos < self.length and self.source[self.pos] != "\n":
            self.pos += 1

    def _skip_block_comment(self) -> None:
        self.pos += 2
        while self.pos < self.length:
            if self.source.startswith("*/", self.pos):
                self.pos += 2
                return
            if self.source[self.pos] == "\n":
                self.line += 1
            self.pos += 1

    def _regex_allowed(self, prev: Token | None) -> bool:
        if prev is None:
            return True
        if prev.kind == "punct":
            return prev.value not in {")", "]", "}", "++", "--"}
        if prev.kind == "id":
            return prev.value in _REGEX_PREV_KEYWORDS
        return False

    def _try_scan_regex(self) -> Token | None:
        start = self.pos
        start_line = self.line
        i = start + 1
        in_class = False
        while i < self.length:
            ch = self.source[i]
            if ch == "\n":
                return None
            if ch == "\\":
                i += 2
                continue
            if ch == "[":
                in_class = True
            elif ch == "]":
                in_class = False
            elif ch == "/" and not in_class:
                i += 1
                while i < self.length and self.source[i].isalpha():
                    i += 1
                self.pos = i
                return Token("regex", self.source[start:i], start_line)
            i += 1
        return None

    def _read_escape(self) -> str:
        self.pos += 1
        if self.pos >= self.length:
            return ""
        ch = self.source[self.pos]
        self.pos += 1
        if ch == "\n":
            self.line += 1
            return ""
        if ch == "\r":
            if self.pos < self.length and self.source[self.pos] == "\n":
                self.pos += 1
            self.line += 1
            return ""
        if ch in _ESCAPES:
            return _ESCAPES[ch]
        if ch == "x" and self.pos + 2 <= self.length:
            hex_part = self.source[self.pos : self.pos + 2]
            if all(c in "0123456789abcdefABCDEF" for c in hex_part):
                self.pos += 2
                return chr(int(hex_part, 16))
        if ch == "u":
            if self.pos < self.length and self.source[self.pos] == "{":
                end = self.source.find("}", self.pos + 1)
                if end != -1 and end > self.pos + 1:
                    hex_part = self.source[self.pos + 1 : end]
                    if all(c in "0123456789abcdefABCDEF" for c in hex_part):
                        self.pos = end + 1
                        return chr(int(hex_part, 16))
            elif self.pos + 4 <= self.length:
                hex_part = self.source[self.pos : self.pos + 4]
                if all(c in "0123456789abcdefABCDEF" for c in hex_part):
                    self.pos += 4
                    return chr(int(hex_part, 16))
        return ch

    def _scan_string(self, quote: str) -> Token:
        start_line = self.line
        self.pos += 1
        chars: list[str] = []
        while self.pos < self.length:
            ch = self.source[self.pos]
            if ch == quote:
                self.pos += 1
                break
            if ch == "\\":
                chars.append(self._read_escape())
                continue
            if ch == "\n":
                self.line += 1
            chars.append(ch)
            self.pos += 1
        return Token("string", "".join(chars), start_line)

    def _scan_template(self) -> Token:
        start_line = self.line
        self.pos += 1
        parts: list[str | TemplateExpr] = []
        chars: list[str] = []
        while self.pos < self.length:
            ch = self.source[self.pos]
            if ch == "`":
                self.pos += 1
                break
            if ch == "\\":
                chars.append(self._read_escape())
                continue
            if ch == "$" and self.pos + 1 < self.length and self.source[self.pos + 1] == "{":
                if chars:
                    parts.append("".join(chars))
                    chars = []
                self.pos += 2
                expr_line = self.line
                expr_start = self.pos
                expr_tokens, closed = self._lex_block(stop_on_brace=True)
                expr_text = self.source[expr_start : self.pos - (1 if closed else 0)].strip()
                parts.append(TemplateExpr(tuple(expr_tokens), expr_line, expr_text))
                continue
            if ch == "\n":
                self.line += 1
            chars.append(ch)
            self.pos += 1
        if chars:
            parts.append("".join(chars))
        return Token("template", tuple(parts), start_line)


# ---------------------------------------------------------------------------
# File model: variable declarations in lexical brace scopes + evaluator
# ---------------------------------------------------------------------------


_CONT_PREV = {
    "=",
    "+",
    "-",
    "*",
    "/",
    "%",
    "&&",
    "||",
    "??",
    "?",
    ":",
    ".",
    "?.",
    ",",
    "(",
    "[",
    "{",
    "=>",
}
_CONT_NEXT = {"+", "-", "*", "/", "%", "&&", "||", "??", "?", ":", ".", "?.", "=>"}
_STATEMENT_KEYWORDS = {"const", "let", "var", "return", "export", "function", "class", "interface", "type", "enum"}


def _truncate_query(text: str) -> tuple[str, bool]:
    cut_positions = [pos for pos in (text.find("?"), text.find("#")) if pos >= 0]
    if not cut_positions:
        return text, False
    cut = min(cut_positions)
    return text[:cut], True


def _extract_initializer(tokens: list[Token], start: int) -> int:
    depth = 0
    j = start
    while j < len(tokens):
        tok = tokens[j]
        val = tok.value
        if depth == 0 and j > start:
            prev = tokens[j - 1]
            prev_val = prev.value
            if val in {";", ","}:
                break
            if tok.line > prev.line:
                if prev_val not in _CONT_PREV and val not in _CONT_NEXT:
                    break
            if val in _STATEMENT_KEYWORDS and prev_val not in _CONT_PREV and tok.line > prev.line:
                break
        if val in {"(", "[", "{"}:
            depth += 1
        elif val in {")", "]", "}"}:
            if depth == 0:
                break
            depth -= 1
        j += 1
    return j


def _find_annotation_equals(tokens: list[Token], start: int) -> int | None:
    paren = bracket = brace = angle = 0
    j = start
    while j < len(tokens):
        val = tokens[j].value
        if val in {"(", "["}:
            paren += 1
        elif val == "]":
            bracket = max(0, bracket - 1)
        elif val == ")":
            paren = max(0, paren - 1)
        elif val == "{":
            brace += 1
        elif val == "}":
            if brace == 0:
                return None
            brace -= 1
        elif val == "<":
            angle += 1
        elif val == ">":
            angle = max(0, angle - 1)
        elif val == "=" and paren == bracket == brace == angle == 0:
            return j
        elif val in {";", ","} and paren == bracket == brace == angle == 0:
            return None
        j += 1
    return None


@dataclass
class FileModel:
    module: str
    source: str
    tokens: list[Token]
    decls: dict[str, list[VarDecl]] = field(default_factory=dict)
    brace_ranges: dict[int, int] = field(default_factory=dict)
    innermost_open: list[int | None] = field(default_factory=list)

    @classmethod
    def build(cls, module: str, source: str) -> FileModel:
        model = cls(module=module, source=source, tokens=_Lexer(source).tokenize())
        stack: list[int] = []
        depths: list[int] = []
        innermost: list[int | None] = []
        for idx, tok in enumerate(model.tokens):
            depths.append(len(stack))
            innermost.append(stack[-1] if stack else None)
            if tok.value == "{":
                stack.append(idx)
            elif tok.value == "}":
                if stack:
                    opening = stack.pop()
                    model.brace_ranges[opening] = idx
        model.innermost_open = innermost
        tokens = model.tokens
        for i, tok in enumerate(tokens):
            if tok.kind != "id" or tok.value not in {"const", "let", "var"}:
                continue
            if i + 1 >= len(tokens) or tokens[i + 1].kind != "id":
                continue
            name_idx = i + 1
            name = tokens[name_idx].value
            k = name_idx + 1
            if k < len(tokens) and tokens[k].value == ":":
                eq_idx = _find_annotation_equals(tokens, k + 1)
                if eq_idx is None:
                    continue
                k = eq_idx
            if k >= len(tokens) or tokens[k].value != "=":
                continue
            init_start = k + 1
            init_end = _extract_initializer(tokens, init_start)
            if init_start >= init_end:
                continue
            opening = innermost[i]
            scope_end = model.brace_ranges.get(opening, len(tokens)) if opening is not None else len(tokens)
            model.decls.setdefault(name, []).append(VarDecl(name, name_idx, init_start, init_end, scope_end, depths[i]))
        return model

    def resolve(self, name: str, use_pos: int) -> VarDecl | None:
        candidates = [decl for decl in self.decls.get(name, ()) if decl.name_idx < use_pos < decl.scope_end]
        if not candidates:
            return None
        return max(candidates, key=lambda decl: (decl.depth, decl.name_idx))


@dataclass(frozen=True)
class Eval:
    parts: tuple[str, ...] = ()
    static: bool = False
    query_only: bool = False
    dynamic: str | None = None


def _strip_outer_parens(tokens: tuple[Token, ...] | list[Token]) -> list[Token]:
    work = list(tokens)
    while len(work) >= 2 and work[0].value == "(" and work[-1].value == ")":
        depth = 0
        wraps = True
        for i, tok in enumerate(work):
            if tok.value == "(":
                depth += 1
            elif tok.value == ")":
                depth -= 1
                if depth == 0 and i != len(work) - 1:
                    wraps = False
                    break
        if not wraps or depth != 0:
            break
        work = work[1:-1]
    return work


def _split_top_level(tokens: list[Token], separator: str) -> list[list[Token]]:
    parts: list[list[Token]] = []
    current: list[Token] = []
    paren = bracket = brace = 0
    for tok in tokens:
        val = tok.value
        if val == "(":
            paren += 1
        elif val == ")":
            paren -= 1
        elif val == "[":
            bracket += 1
        elif val == "]":
            bracket -= 1
        elif val == "{":
            brace += 1
        elif val == "}":
            brace -= 1
        if val == separator and paren == bracket == brace == 0:
            parts.append(current)
            current = []
        else:
            current.append(tok)
    parts.append(current)
    return parts


def _split_top_level_conditional(tokens: list[Token]) -> tuple[list[Token], list[Token], list[Token]] | None:
    paren = bracket = brace = 0
    question_idx = -1
    nested = 0
    colon_idx = -1
    for i, tok in enumerate(tokens):
        val = tok.value
        if val == "(":
            paren += 1
        elif val == ")":
            paren -= 1
        elif val == "[":
            bracket += 1
        elif val == "]":
            bracket -= 1
        elif val == "{":
            brace += 1
        elif val == "}":
            brace -= 1
        if paren or bracket or brace:
            continue
        if val == "?":
            if question_idx == -1:
                question_idx = i
            else:
                nested += 1
        elif val == ":" and question_idx != -1:
            if nested == 0:
                colon_idx = i
                break
            nested -= 1
    if question_idx == -1 or colon_idx == -1:
        return None
    return (
        tokens[:question_idx],
        tokens[question_idx + 1 : colon_idx],
        tokens[colon_idx + 1 :],
    )


def _find_matching_close(tokens: list[Token], open_idx: int, open_val: str, close_val: str) -> int | None:
    depth = 0
    for i in range(open_idx, len(tokens)):
        if tokens[i].value == open_val:
            depth += 1
        elif tokens[i].value == close_val:
            depth -= 1
            if depth == 0:
                return i
    return None


class _Evaluator:
    def __init__(self, model: FileModel) -> None:
        self.model = model

    def eval(
        self,
        tokens: tuple[Token, ...] | list[Token],
        lookup_pos: int,
        stack: frozenset[tuple[str, int]] = frozenset(),
    ) -> Eval:
        work = _strip_outer_parens(tokens)
        if not work:
            return Eval(dynamic="empty expression")

        if len(work) == 1:
            tok = work[0]
            if tok.kind == "string":
                return self._literal_eval(tok.value)
            if tok.kind == "template":
                return self._eval_template(tok, lookup_pos, stack)
            if tok.kind == "id":
                return self._eval_identifier(tok.value, lookup_pos, stack)
            return Eval(dynamic=f"non-literal token {tok.value!r}")

        conditional = _split_top_level_conditional(work)
        if conditional is not None:
            _condition, consequent, alternate = conditional
            cons_eval = self.eval(consequent, lookup_pos, stack)
            alt_eval = self.eval(alternate, lookup_pos, stack)
            cons_ok = cons_eval.query_only or self._is_empty_static(cons_eval)
            alt_ok = alt_eval.query_only or self._is_empty_static(alt_eval)
            if cons_ok and alt_ok and (cons_eval.query_only or alt_eval.query_only):
                return Eval(query_only=True, static=True)
            detail = cons_eval.dynamic or alt_eval.dynamic or "branch is not a query fragment"
            return Eval(dynamic=f"conditional path expression ({detail})")

        plus_parts = _split_top_level(work, "+")
        if len(plus_parts) > 1:
            combined: list[str] = []
            static = True
            for operand in plus_parts:
                if not operand:
                    return Eval(dynamic="empty concatenation operand")
                ev = self.eval(operand, lookup_pos, stack)
                if ev.dynamic is not None:
                    return Eval(dynamic=f"non-literal concatenation: {ev.dynamic}")
                if ev.query_only:
                    return Eval(parts=("".join(combined),), static=static, query_only=not combined)
                combined.extend(ev.parts)
                static = static and ev.static
                full = "".join(combined)
                truncated, hit_query = _truncate_query(full)
                if hit_query:
                    return Eval(parts=(truncated,), static=static)
            return Eval(parts=("".join(combined),), static=static)

        if work[0].kind == "id":
            if len(work) >= 3 and work[1].value == "(":
                close_idx = _find_matching_close(work, 1, "(", ")")
                if close_idx == len(work) - 1:
                    call_name = work[0].value
                    if call_name == "toQueryString":
                        return Eval(query_only=True, static=True)
                    return Eval(dynamic=f"call {call_name}(...) is not a static path")
            if len(work) >= 5 and work[1].value in {".", "?."} and work[2].kind == "id":
                close_idx = _find_matching_close(work, 3, "(", ")")
                if (
                    close_idx == len(work) - 1
                    and work[2].value == "toString"
                    and work[0].value
                    in {
                        "qs",
                        "params",
                        "searchParams",
                        "usp",
                    }
                ):
                    return Eval(query_only=True, static=True)
            if work[0].value == "new":
                return Eval(dynamic="constructed URLSearchParams/object is not a static path")
            if work[0].value == "String" and len(work) >= 3 and work[1].value == "(":
                return Eval(dynamic="String(...) conversion is not a static path")
        return Eval(dynamic="expression is not a static string/template/constant")

    @staticmethod
    def _is_empty_static(ev: Eval) -> bool:
        return ev.dynamic is None and ev.static and "".join(ev.parts) == ""

    @staticmethod
    def _literal_eval(value: str) -> Eval:
        if value.startswith("?"):
            return Eval(query_only=True, static=True)
        truncated, _ = _truncate_query(value)
        return Eval(parts=(truncated,), static=True)

    def _eval_identifier(
        self,
        name: str,
        lookup_pos: int,
        stack: frozenset[tuple[str, int]],
    ) -> Eval:
        decl = self.model.resolve(name, lookup_pos)
        if decl is None:
            return Eval(dynamic=f"unresolved identifier `{name}`")
        key = (decl.name, decl.name_idx)
        if key in stack:
            return Eval(dynamic=f"recursive identifier `{name}`")
        init_tokens = self.model.tokens[decl.init_start : decl.init_end]
        return self.eval(init_tokens, decl.name_idx, stack | {key})

    def _is_query_expr(
        self,
        tokens: tuple[Token, ...],
        lookup_pos: int,
        stack: frozenset[tuple[str, int]],
    ) -> bool:
        return self.eval(tokens, lookup_pos, stack).query_only

    def _is_param_slot(
        self,
        parts: tuple[str | TemplateExpr, ...],
        expr_index: int,
        current: str,
        lookup_pos: int,
        stack: frozenset[tuple[str, int]],
    ) -> bool:
        if not current.endswith("/"):
            return False
        for part in parts[expr_index + 1 :]:
            if isinstance(part, str):
                if not part:
                    continue
                if part[0] in "?#":
                    return True
                return part[0] == "/"
            nxt_eval = self.eval(part.tokens, lookup_pos, stack)
            if nxt_eval.query_only:
                continue
            if nxt_eval.dynamic is not None:
                return False
            nxt_text = "".join(nxt_eval.parts)
            if not nxt_text:
                continue
            if nxt_text[0] in "?#":
                return True
            return nxt_text[0] == "/"
        return True

    def _eval_template(
        self,
        tok: Token,
        lookup_pos: int,
        stack: frozenset[tuple[str, int]],
    ) -> Eval:
        parts: tuple[str | TemplateExpr, ...] = tok.value
        combined = ""
        had_param = False
        hit_query = False
        for idx, part in enumerate(parts):
            if isinstance(part, str):
                truncated, found_query = _truncate_query(part)
                combined += truncated
                if found_query:
                    hit_query = True
                    break
                continue
            if self._is_query_expr(part.tokens, lookup_pos, stack):
                hit_query = True
                break
            ev = self.eval(part.tokens, lookup_pos, stack)
            if ev.query_only:
                hit_query = True
                break
            if ev.dynamic is None:
                combined += "".join(ev.parts)
                if not ev.static:
                    had_param = True
            elif self._is_param_slot(parts, idx, combined, lookup_pos, stack):
                combined += PARAM_SEGMENT
                had_param = True
            else:
                return Eval(
                    dynamic=(
                        f"template interpolation `${{{part.text}}}` is not a literal constant "
                        f"or complete parameter segment ({ev.dynamic})"
                    )
                )
            truncated, found_query = _truncate_query(combined)
            if found_query:
                combined = truncated
                hit_query = True
                break
        if not combined and hit_query:
            return Eval(query_only=True, static=True)
        return Eval(parts=(combined,), static=not had_param)


# ---------------------------------------------------------------------------
# Scanned findings
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    origin: str  # explicit_literal | resolved_call
    module: str
    line: int
    path: str
    method: str
    expression: str

    @property
    def identity(self) -> tuple[str, str, str, int]:
        return (self.origin, self.module, self.path, self.line)


@dataclass(frozen=True)
class DynamicSite:
    module: str
    line: int
    symbol: str
    callee: str
    expression: str
    reason: str


@dataclass
class ScanReport:
    scanned_files: tuple[str, ...]
    findings: list[Finding]
    dynamic_sites: list[DynamicSite]
    explicit_literals_seen: int
    relative_calls_seen: int
    finite_dynamic_keys: tuple[tuple[str, int, str, str], ...] = ()


def canonicalize_path(path: str) -> str:
    """Canonicalize OpenAPI/frontend placeholders without merging distinct routes."""
    return _PARAM_RE.sub(PARAM_SEGMENT, path)


def _first_argument(tokens: list[Token], open_paren_idx: int) -> tuple[list[Token], int]:
    arguments, end = _call_arguments(tokens, open_paren_idx)
    return (arguments[0] if arguments else []), end


def _call_arguments(tokens: list[Token], open_paren_idx: int) -> tuple[list[list[Token]], int]:
    """Split a call's arguments without being confused by nested objects/types."""
    arguments: list[list[Token]] = []
    depth = 0
    start = open_paren_idx + 1
    for j in range(start, len(tokens)):
        val = tokens[j].value
        if val in {"(", "[", "{"}:
            depth += 1
        elif val in {")", "]", "}"}:
            if val == ")" and depth == 0:
                arguments.append(tokens[start:j])
                return arguments, j
            depth -= 1
        elif val == "," and depth == 0:
            arguments.append(tokens[start:j])
            start = j + 1
    return arguments, len(tokens) - 1


def _direct_fetch_method(arguments: list[list[Token]]) -> str:
    """Read a literal RequestInit.method; fetch defaults to GET."""
    if len(arguments) < 2:
        return "GET"
    init = arguments[1]
    if len(init) >= 2 and init[0].value == "{" and init[-1].value == "}":
        init = init[1:-1]
    for member in _split_top_level(init, ","):
        if len(member) >= 3 and member[0].value == "method" and member[1].value == ":":
            value = member[2]
            if value.kind == "string":
                return value.value.upper()
            return "?"
    return "GET"


def _skip_type_args(tokens: list[Token], lt_idx: int) -> int | None:
    depth = 0
    for j in range(lt_idx, len(tokens)):
        val = tokens[j].value
        if val == "<":
            depth += 1
        elif val == ">":
            depth -= 1
            if depth == 0:
                return j + 1
    return None


def _enclosing_function(tokens: list[Token], idx: int) -> str:
    best_name = "<module>"
    best_open = -1
    for i, tok in enumerate(tokens):
        if tok.kind != "id" or tok.value != "function" or i + 1 >= len(tokens):
            continue
        name_tok = tokens[i + 1]
        if name_tok.kind != "id":
            continue
        j = i + 2
        while j < len(tokens) and tokens[j].value != "{" and tokens[j].value != ";":
            j += 1
        if j >= len(tokens) or tokens[j].value != "{":
            continue
        close = None
        depth = 0
        for k in range(j, len(tokens)):
            if tokens[k].value == "{":
                depth += 1
            elif tokens[k].value == "}":
                depth -= 1
                if depth == 0:
                    close = k
                    break
        if close is not None and j < idx < close and j > best_open:
            best_open = j
            best_name = name_tok.value
    return best_name


def _expression_text(tokens: list[Token], limit: int = 160) -> str:
    pieces: list[str] = []
    for tok in tokens:
        if tok.kind == "string":
            pieces.append(repr(tok.value))
        elif tok.kind == "template":
            raw = []
            for part in tok.value:
                raw.append(part if isinstance(part, str) else "${" + part.text + "}")
            pieces.append("`" + "".join(raw) + "`")
        else:
            pieces.append(str(tok.value))
    text = " ".join(pieces)
    return text[:limit]


_API_METHODS = {"get", "post", "put", "patch", "del", "postFormData", "download", "fetchBlob", "text", "openWs"}
_METHOD_NAMES = {
    "get": "GET",
    "post": "POST",
    "put": "PUT",
    "patch": "PATCH",
    "del": "DELETE",
    "postFormData": "POST",
    "download": "GET",
    "fetchBlob": "GET",
    "text": "GET",
    "openWs": "WS",
}
_DIRECT_CALLS = {"fetchWithTimeout", "fetch"}


def scan_source(module: str, source: str) -> tuple[list[Finding], list[DynamicSite], int, int]:
    model = FileModel.build(module, source)
    evaluator = _Evaluator(model)
    tokens = model.tokens
    findings: list[Finding] = []
    dynamic_sites: list[DynamicSite] = []
    explicit_seen = 0

    # Primary inventory: every literal whose own source begins with /api/v1.
    for idx, tok in enumerate(tokens):
        if tok.kind not in {"string", "template"}:
            continue
        raw_text = (
            tok.value
            if tok.kind == "string"
            else "".join(part if isinstance(part, str) else "${" + part.text + "}" for part in tok.value)
        )
        is_prefixed_template = (
            tok.kind == "template" and len(tok.value) > 1 and isinstance(tok.value[0], str) and tok.value[0] == API_BASE
        )
        if not raw_text.startswith(API_BASE + "/") and not is_prefixed_template:
            continue
        explicit_seen += 1
        ev = evaluator.eval([tok], idx, frozenset())
        if ev.dynamic is not None:
            dynamic_sites.append(
                DynamicSite(
                    module,
                    tok.line,
                    _enclosing_function(tokens, idx),
                    "literal",
                    raw_text[:120],
                    f"explicit /api/v1 literal is dynamic: {ev.dynamic}",
                )
            )
            continue
        if ev.query_only:
            continue
        raw_path = "".join(ev.parts)
        path = canonicalize_path(raw_path)
        if path.startswith(API_BASE + "/"):
            findings.append(Finding("explicit_literal", module, tok.line, path, "*", raw_text[:160]))

    # Supplemental inventory: concrete calls whose argument resolves to /api/v1/...
    relative_seen = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.kind != "id":
            i += 1
            continue
        callee = ""
        method = ""
        open_idx: int | None = None
        if tok.value == "api" and i + 2 < len(tokens) and tokens[i + 1].value in {".", "?."}:
            member = tokens[i + 2]
            if member.kind != "id" or member.value not in _API_METHODS:
                i += 1
                continue
            k = i + 3
            if k < len(tokens) and tokens[k].value == "<":
                after_types = _skip_type_args(tokens, k)
                if after_types is None:
                    i += 1
                    continue
                k = after_types
            if k < len(tokens) and tokens[k].value == "(":
                callee = f"api.{member.value}"
                method = _METHOD_NAMES[member.value]
                open_idx = k
        elif tok.value in _DIRECT_CALLS:
            prev = tokens[i - 1] if i > 0 else None
            if prev is not None and prev.value in {".", "?.", "function"}:
                i += 1
                continue
            k = i + 1
            if k < len(tokens) and tokens[k].value == "<":
                after_types = _skip_type_args(tokens, k)
                if after_types is not None and after_types < len(tokens) and tokens[after_types].value == "(":
                    k = after_types
            if k < len(tokens) and tokens[k].value == "(":
                callee = tok.value
                method = "?"
                open_idx = k
        if open_idx is None:
            i += 1
            continue
        call_token_index = i
        i += 1
        arguments, _end = _call_arguments(tokens, open_idx)
        arg_tokens = arguments[0] if arguments else []
        if not arg_tokens:
            dynamic_sites.append(
                DynamicSite(
                    module,
                    tok.line,
                    _enclosing_function(tokens, call_token_index),
                    callee,
                    "",
                    "empty path argument",
                )
            )
            continue
        ev = evaluator.eval(arg_tokens, i, frozenset())
        expr_text = _expression_text(arg_tokens)
        if ev.dynamic is not None:
            dynamic_sites.append(
                DynamicSite(
                    module,
                    tok.line,
                    _enclosing_function(tokens, call_token_index),
                    callee,
                    expr_text,
                    ev.dynamic,
                )
            )
            continue
        if ev.query_only:
            continue
        raw_path = "".join(ev.parts)
        if callee.startswith("api."):
            if callee == "api.text" or callee == "api.openWs":
                full_path = raw_path
            elif callee in {"api.download", "api.fetchBlob"}:
                full_path = raw_path if raw_path.startswith("/api/") else f"{API_BASE}{raw_path}"
            else:
                full_path = f"{API_BASE}{raw_path}"
        else:
            full_path = raw_path
            method = _direct_fetch_method(arguments)
        if not full_path.startswith(API_BASE + "/"):
            continue
        relative_seen += 1
        path = canonicalize_path(full_path)
        findings.append(Finding("resolved_call", module, tok.line, path, method, expr_text))

    return findings, dynamic_sites, explicit_seen, relative_seen


def scan_repository(api_dir: Path = API_DIR) -> ScanReport:
    files = sorted([*api_dir.rglob("*.ts"), *SRC_DIR.rglob("*.vue")])
    findings: list[Finding] = []
    dynamic_sites: list[DynamicSite] = []
    explicit_seen = 0
    relative_seen = 0
    modules: list[str] = []
    for file_path in files:
        rel = file_path.relative_to(ROOT).as_posix()
        modules.append(rel)
        source = file_path.read_text(encoding="utf-8")
        file_findings, file_dynamic, file_explicit_seen, file_relative_seen = scan_source(rel, source)
        findings.extend(file_findings)
        dynamic_sites.extend(file_dynamic)
        explicit_seen += file_explicit_seen
        relative_seen += file_relative_seen
    finite_dynamic_keys = tuple(
        key for key in (_finite_dynamic_key(finding) for finding in findings) if key in FINITE_DYNAMIC_ROUTE_EXPANSIONS
    )
    expanded_findings: list[Finding] = []
    for finding in findings:
        expanded_findings.extend(FINITE_DYNAMIC_ROUTE_EXPANSIONS.get(_finite_dynamic_key(finding), (finding,)))
    findings = expanded_findings
    findings.extend(DYNAMIC_ROUTE_CONTRACTS)
    return ScanReport(tuple(modules), findings, dynamic_sites, explicit_seen, relative_seen, finite_dynamic_keys)


# ---------------------------------------------------------------------------
# Module -> authoritative/allowed hosts (maintenance table)
# ---------------------------------------------------------------------------

# Maintenance rule: any new/changed frontend/src/api module with a path-bearing
# helper must be added here in the same change, cross-checked against
# docs/FRONTEND_ROUTE_MAP.md and the real router mounts in each *_hub/main.py.
# A single-host tuple is asserted against that exact host. A shared module lists
# every host allowed to serve it; layer 2 then requires the route in the union of
# those hosts, and the delivery report shows the per-host distribution. The legacy
# monolith is covered by the layer-1 seven-host union; standalone host ownership is
# checked here. ``itsm_hub`` is the sixth independent host and owns the new ITSM
# workbench, workflow/notification/domain-event/master-data write surfaces.
MODULE_HOST_MAP: dict[str, tuple[str, ...]] = {
    "frontend/src/api/aamPortal.ts": ("aam_portal",),
    # C3: AAM IGA (antigravity v37) is served only by the AAM portal.
    "frontend/src/api/aamIga.ts": ("aam_portal",),
    # client.ts carries the shared auth refresh/ws-ticket/download-ticket paths;
    # every standalone host mounts auth.router.
    "frontend/src/api/client.ts": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
        "itsm_hub",
    ),
    "frontend/src/api/infraOps.ts": ("infra_ops",),
    # Shared legacy ITSM reads + personal inbox receipt are mounted on every standalone
    # host (including the new sixth host); exclusive workbench writes use itsmPortal.ts.
    "frontend/src/api/itsm.ts": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
        "itsm_hub",
    ),
    # C3: Stage A ITSM workbench and shared-foundation frontends are itsm_hub-only.
    # The files are delivered by antigravity; registrations are declared now so the
    # mapping gate is ready when they appear and no route can fall back to old hosts.
    "frontend/src/api/itsmPortal.ts": ("itsm_hub",),
    "frontend/src/api/workflowCenter.ts": ("itsm_hub",),
    "frontend/src/api/notificationCenter.ts": ("itsm_hub",),
    # Executive metrics/release journey panels are consumed by these three frontends.
    "frontend/src/api/metrics.ts": ("dev_release_hub", "release_audit_hub", "obs_collab"),
    "frontend/src/api/obsCollab.ts": ("obs_collab",),
    "frontend/src/api/paas.ts": ("dev_release_hub",),
    # Quality gate + test-env panels are consumed by dev-release and release-audit.
    "frontend/src/api/qaGate.ts": ("dev_release_hub", "release_audit_hub"),
    # Secrets & certificate ledger (round 5 D-52/A-45): mounted on the AAM host, whose
    # console 秘钥与证书 tab is the only consumer.
    "frontend/src/api/secrets.ts": ("aam_portal",),
    # Mixed-domain facade: exact path-prefix ownership is narrowed in PREFIX_HOST_MAP.
    "frontend/src/api/round3Subsystems.ts": ("infra_ops", "release_audit_hub", "obs_collab"),
    # A-74 domain split. Keep the legacy facade above while importers migrate;
    # these are the authoritative module names in the antigravity worktree.
    "frontend/src/api/servicePortal.ts": ("infra_ops", "obs_collab"),
    "frontend/src/api/drBcm.ts": ("infra_ops",),
    "frontend/src/api/pamCompliance.ts": ("infra_ops", "release_audit_hub"),
    "frontend/src/api/handover.ts": ("obs_collab",),
    "frontend/src/api/topology.ts": ("infra_ops", "obs_collab"),
    "frontend/src/api/aiops.ts": ("obs_collab",),
    "frontend/src/api/finops.ts": ("infra_ops",),
    "frontend/src/api/platform/apps.ts": ("dev_release_hub",),
    "frontend/src/api/platform/collab.ts": ("obs_collab",),
    # Global capabilities endpoint is mounted by every standalone host.
    "frontend/src/api/platform/common.ts": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
    ),
    "frontend/src/api/platform/packages.ts": ("dev_release_hub",),
    "frontend/src/api/platform/pipelines.ts": ("dev_release_hub",),
    "frontend/src/api/platform/registries.ts": ("dev_release_hub",),
    "frontend/src/api/platform/variables.ts": ("dev_release_hub",),
    # Direct Vue transports follow the same owning-host contract as API helpers.
    "frontend/src/components/BankOpsShell.vue": ("infra_ops", "obs_collab"),
    "frontend/src/components/BankSubsystemShell.vue": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/ChangePasswordModal.vue": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
    ),
    "frontend/src/components/AuthImage.vue": ("dev_release_hub", "obs_collab"),
    "frontend/src/components/cmdb/LegacyEnvAssetsPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/compliance/ComplianceAuditWorkbench.vue": ("release_audit_hub",),
    "frontend/src/components/modals/ChannelModal.vue": ("obs_collab",),
    "frontend/src/components/modals/ResetPasswordModal.vue": ("aam_portal",),
    "frontend/src/components/modals/RuleModal.vue": ("obs_collab",),
    "frontend/src/components/modals/UserModal.vue": ("aam_portal",),
    "frontend/src/components/release/AiReleaseAuditPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/release/ReleaseAuditHistoryPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/release/ReleaseKnowledgePanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/release/StandardPipelinesPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/release/legacy/LegacyReleaseBatchDeployPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/release/legacy/LegacyReleasePipelinesPanel.vue": (
        "dev_release_hub",
        "release_audit_hub",
    ),
    "frontend/src/components/ssh/SshJitModal.vue": ("infra_ops",),
    "frontend/src/components/ssh/SshSftpDrawer.vue": ("infra_ops",),
    "frontend/src/views/AlertsView.vue": ("obs_collab",),
    "frontend/src/views/AppCenterView.vue": ("dev_release_hub",),
    "frontend/src/views/AuditView.vue": ("release_audit_hub",),
    "frontend/src/views/BatchView.vue": ("infra_ops",),
    "frontend/src/views/LoginView.vue": ("aam_portal",),
    "frontend/src/views/MonitorCollabView.vue": ("obs_collab",),
    "frontend/src/views/ObservabilityView.vue": ("obs_collab",),
    "frontend/src/views/ReleaseSettingsView.vue": ("release_audit_hub",),
    "frontend/src/views/UsersView.vue": ("aam_portal",),
    "frontend/src/views/subsystems/ReleaseAuditSubsystemView.vue": ("release_audit_hub",),
}

# Prefix ownership for mixed-domain modules. First matching prefix (longest first)
# wins; a finding in such a module with no matching prefix fails the mapping gate.
# Code/mount evidence (2026-12-21):
# * portal: service_portal/router mounted by infra_ops and obs_collab; service_portal
#   is part of the infra-ops domain in docs/ARCHITECTURE.md and ServicePortalView is
#   embedded by ObservabilityCollabView.
# * dr-bcm/finops/ssh: infra_ops entry; * pam: infra_ops + release_audit_hub (the
#   compliance workbench in release-audit consumes PAM sessions and both mount pam.router).
# * cmdb: authority is infra_ops; obs_collab also mounts cmdb.router for TopologyImpactPanel.
# * obs-collab: obs_collab mounts handover/aiops routers; compliance: release_audit_hub.
PREFIX_HOST_MAP: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "frontend/src/api/pamCompliance.ts": (
        ("/api/v1/compliance/", ("release_audit_hub",)),
        ("/api/v1/pam/", ("infra_ops", "release_audit_hub")),
    ),
    **{
        module: (
            ("/api/v1/master-data", ("itsm_hub",)),
            ("/api/v1/domain-events", ("itsm_hub",)),
            ("/api/v1/notifications/", ("itsm_hub",)),
            ("/api/v1/workflow/", ("itsm_hub",)),
            ("/api/v1/itsm/", ("itsm_hub",)),
            ("/api/v1/auth/", ("itsm_hub",)),
        )
        for module in (
            "frontend/src/api/itsmPortal.ts",
            "frontend/src/api/workflowCenter.ts",
            "frontend/src/api/notificationCenter.ts",
        )
    },
}


# ---------------------------------------------------------------------------
# D-89 resolved OpenAPI migration allowance (frozen Round-7 b714b90 baseline)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RemovedRouteAllowance:
    """A deliberately removed method+path, with an expiry and cleanup discipline."""

    host: str
    method: str
    path: str
    expires: date
    reason: str
    cleanup: str


ITSM_WRITE_MIGRATION_EXPIRES = date(2027, 1, 31)
ITSM_WRITE_MIGRATION_REASON = (
    "C1/D-89 计划内权威迁移：ITSM 变更/重大故障权威写从 release-audit 迁到 itsm_hub；"
    "旧宿主保留共享 GET 与个人收件箱回执，release 合规域不受影响"
)
ITSM_WRITE_MIGRATION_CLEANUP = (
    "到期前确认前端写调用与 E2E 夹具已全部改走 itsm_hub，删除本允许清单并刷新基线；"
    "新写调用只允许登记到 itsm_hub，禁止重新挂回 release_audit_hub 或延长旧兼容写"
)

# Stage A A-77 (v37): the AAM IGA / machine-identity routes are a planned addition
# confined to this namespace on the aam_portal host. The layer-4 digest check treats
# only this prefix as a planned aam_portal delta; anything else still fails closed,
# and the same prefix is forbidden on every other host (the legacy monolith mounts
# aam_api_router, so IGA must never be added to that shared aggregate).
AAM_IGA_PATH_PREFIX = "/api/v1/aam/iga/"

# Exactly the 19 authoritative write routes present on release-audit at b714b90
# that are intentionally absent after D-89. POST /itsm/inbox/{item_id}/read is the
# personal read receipt and therefore is NOT in this allowance.
ITSM_WRITE_REMOVALS: tuple[RemovedRouteAllowance, ...] = tuple(
    RemovedRouteAllowance(
        host="release_audit_hub",
        method=method,
        path=path,
        expires=ITSM_WRITE_MIGRATION_EXPIRES,
        reason=ITSM_WRITE_MIGRATION_REASON,
        cleanup=ITSM_WRITE_MIGRATION_CLEANUP,
    )
    for method, path in (
        ("POST", "/api/v1/itsm/changes"),
        ("DELETE", "/api/v1/itsm/changes/{change_id}"),
        ("PUT", "/api/v1/itsm/changes/{change_id}"),
        ("POST", "/api/v1/itsm/changes/{change_id}/approvals"),
        ("POST", "/api/v1/itsm/changes/{change_id}/approvals/{stage}/decide"),
        ("POST", "/api/v1/itsm/changes/{change_id}/approve"),
        ("POST", "/api/v1/itsm/changes/{change_id}/execute"),
        ("POST", "/api/v1/itsm/changes/{change_id}/executions"),
        ("POST", "/api/v1/itsm/changes/{change_id}/post-review"),
        ("POST", "/api/v1/itsm/changes/{change_id}/pvt"),
        ("POST", "/api/v1/itsm/changes/{change_id}/reject"),
        ("POST", "/api/v1/itsm/changes/{change_id}/rollback"),
        ("POST", "/api/v1/itsm/changes/{change_id}/start-pvt"),
        ("POST", "/api/v1/itsm/changes/{change_id}/submit"),
        ("POST", "/api/v1/itsm/emergency-exemptions"),
        ("POST", "/api/v1/itsm/incidents"),
        ("PUT", "/api/v1/itsm/incidents/{incident_id}"),
        ("POST", "/api/v1/itsm/incidents/{incident_id}/actions/{action_index}/close"),
        ("POST", "/api/v1/itsm/incidents/{incident_id}/close"),
    )
)

# Frozen from git b714b90 using the same canonical method+path+WS digest as the
# host_paths fixture. Existing hosts must not drift; release-audit may only lose
# the explicitly allowlisted ITSM authoritative writes (162 routes remain).
ROUND7_ROUTE_DIGESTS: dict[str, str] = {
    "main": "d1389265588a997f3ca9c4f7b586a357b8654912ab60a32c43109840cb18c28e",
    "aam_portal": "d250ec3611b5b1d3764d4b00606153ce816ea9625db36b54e4224decef337d12",
    "dev_release_hub": "e0324b539dc1f1db00855f50c72b3310c0f80cba3895de43fd1017b58cf12a53",
    "release_audit_hub": "636640315a486e2e00ba6000b5627b40ee5df67e82b8fbdf4ba7aa05ee01a9f5",
    "infra_ops": "10dc2921e18f3c27f0df1c751b95b070f19523518d49776d8d08406e3640ec47",
    "obs_collab": "497b9c91ff96f0ab5b8a9caa9ab18d8203680e2ac2a31a64eee7f9c45322da03",
}
RELEASE_AUDIT_POST_MIGRATION_ROUTES = 162
RELEASE_AUDIT_POST_MIGRATION_DIGEST = (
    "3635da7b540acadb893326adc000a9bbacd3a9f901a0c68b4ddb217c814c9f8c"
)


def _finite_dynamic_key(finding: Finding) -> tuple[str, int, str, str]:
    return finding.module, finding.line, finding.method, finding.path


# Finite UI action variables must expand to their real routes; treating the
# whole suffix as an opaque {param} would hide method/path drift.
def _finite_action_routes(
    module: str,
    line: int,
    method: str,
    prefix: str,
    actions: tuple[str, ...],
) -> tuple[tuple[str, int, str, str], tuple[Finding, ...]]:
    key = (module, line, method, f"{prefix}/{{param}}")
    findings = tuple(
        Finding("resolved_call", module, line, f"{prefix}/{action}", method, f"finite action={action}")
        for action in actions
    )
    return key, findings


FINITE_DYNAMIC_ROUTE_EXPANSIONS: dict[tuple[str, int, str, str], tuple[Finding, ...]] = dict(
    [
        _finite_action_routes(
            "frontend/src/components/ssh/SshJitModal.vue",
            158,
            "POST",
            "/api/v1/pam/grants/{param}",
            ("approve", "reject"),
        ),
    ]
)


# ---------------------------------------------------------------------------
# Dynamic transport registry (non-literal call sites, not route gaps)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DynamicCallEntry:
    module: str
    symbol: str
    callee: str
    expression: str
    expires: date
    reason: str
    cleanup: str


DYNAMIC_CALL_REGISTRY: tuple[DynamicCallEntry, ...] = (
    # expires: 2027-03-31 | 通用传输层形参，不是端点；统一客户端改造时清理
    DynamicCallEntry(
        module="frontend/src/api/client.ts",
        symbol="fetchWithTimeout",
        callee="fetch",
        expression="url",
        expires=date(2027, 3, 31),
        reason="通用传输层 fetchWithTimeout 的形参 url，由上层调用方传入，不是端点字面量",
        cleanup="保持仅扫描具体 fetchWithTimeout/api.* 调用；传输层抽为统一客户端时移除此登记",
    ),
    # expires: 2027-03-31 | 通用请求入口拼接，不是端点；统一客户端改造时清理
    DynamicCallEntry(
        module="frontend/src/api/client.ts",
        symbol="rawRequest",
        callee="fetchWithTimeout",
        expression="absolute ? path : `${API_BASE}${path}`",
        expires=date(2027, 3, 31),
        reason="rawRequest 是通用请求入口，path 为形参；具体端点由 api.* 调用处逐一扫描",
        cleanup="端点调用必须继续使用字面量或本地 const；重构传输层时移除此登记并复核无动态前缀构造",
    ),
    DynamicCallEntry(
        module="frontend/src/components/AuthImage.vue",
        symbol="resolveImage",
        callee="api.fetchBlob",
        expression="raw",
        expires=date(2027, 3, 31),
        reason="Markdown 图片 URL 是运行时 prop；仅允许同源 /api/ 附件，GET 路径由上传接口响应生成",
        cleanup="图片上传响应改为稳定附件 DTO 后登记具体 method+path+host，并移除此通用 prop 动态点",
    ),
    DynamicCallEntry(
        module="frontend/src/views/AppCenterView.vue",
        symbol="loadArchitectureImage",
        callee="api.fetchBlob",
        expression="url",
        expires=date(2027, 3, 31),
        reason="架构图 GET URL 来自应用详情 architecture_image_url，而非前端静态路由字面量",
        cleanup="架构图响应固定为 /api/v1/apps/{app_id}/architecture/image 后改由 ID 构造并纳入静态扫描",
    ),
    DynamicCallEntry(
        module="frontend/src/views/AuditView.vue",
        symbol="exportCsv",
        callee="api.download",
        expression="query ? `/audit/export?${query}` : '/audit/export'",
        expires=date(2027, 3, 31),
        reason="审计导出按是否有查询串选择两个等价格式化分支，GET /api/v1/audit/export 契约不变",
        cleanup="统一由 URLSearchParams 构造单一模板后移除此动态登记",
    ),
)


# Dynamic transports still have concrete HTTP contracts. These findings are
# checked by the same method+path+host assertions as statically resolved calls.
DYNAMIC_ROUTE_CONTRACTS: tuple[Finding, ...] = (
    Finding(
        "resolved_call",
        "frontend/src/components/AuthImage.vue",
        32,
        "/api/v1/wiki/{param}/images/{param}",
        "GET",
        "raw (wiki attachment URL)",
    ),
    Finding(
        "resolved_call",
        "frontend/src/views/AppCenterView.vue",
        112,
        "/api/v1/apps/{param}/architecture/image",
        "GET",
        "url (architecture_image_url)",
    ),
    Finding(
        "resolved_call",
        "frontend/src/views/AuditView.vue",
        125,
        "/api/v1/audit/export",
        "GET",
        "conditional audit export query",
    ),
)


# ---------------------------------------------------------------------------
# Explicit first-run gap whitelist
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GapEntry:
    origin: str
    module: str
    path: str
    expires: date
    reason: str
    cleanup: str


# First-round baseline (2026-12-21): 4 real missing paths. All four were dead
# frontend helpers removed by A-53 (round 6, 2026-12-23), so the whitelist is now
# empty. Adding an entry here is the only accepted way to keep a real gap from
# failing; every entry must carry an expiry date and an actionable cleanup plan.
GAP_WHITELIST: tuple[GapEntry, ...] = ()


# ---------------------------------------------------------------------------
# Contract fixtures and assertions
# ---------------------------------------------------------------------------


def _load_host_openapi_documents(tmp_path: Path) -> dict[str, dict[str, Any]]:
    """Build all seven OpenAPI documents directly from app objects.

    Importing these modules and calling app.openapi() does not enter lifespan, so
    there is no DB initialization/seeding, subprocess, network I/O or repo write.
    The infra/obs/itsm factories receive a throw-away tmp dist path so static hosting
    registration stays isolated from frontend build outputs.
    """
    from backend.aam_portal.main import app as aam_app
    from backend.dev_release_hub.main import app as dev_release_app
    from backend.infra_ops.main import create_infra_app
    from backend.itsm_hub.main import create_itsm_app
    from backend.main import app as main_app
    from backend.obs_collab.main import create_obs_collab_app
    from backend.release_audit_hub.main import app as release_audit_app

    apps = {
        "main": main_app,
        "aam_portal": aam_app,
        "dev_release_hub": dev_release_app,
        "release_audit_hub": release_audit_app,
        "infra_ops": create_infra_app(frontend_dist=tmp_path / "infra-ops-empty-dist"),
        "obs_collab": create_obs_collab_app(frontend_dist=tmp_path / "obs-collab-empty-dist"),
        "itsm_hub": create_itsm_app(frontend_dist=tmp_path / "itsm-empty-dist"),
    }
    return {
        host: {
            **app.openapi(),
            "x-websocket-paths": _resolved_websocket_paths(app),
        }
        for host, app in apps.items()
    }


def _resolved_websocket_paths(app: Any) -> list[str]:
    """Resolve eager routes and FastAPI's lazy _IncludedRouter candidates."""
    from fastapi.routing import APIWebSocketRoute

    paths: list[str] = []

    def visit(route: Any) -> None:
        effective_candidates = getattr(route, "effective_candidates", None)
        if callable(effective_candidates):
            for candidate in effective_candidates():
                visit(candidate)
            return
        effective = getattr(route, "starlette_route", None) or route
        if isinstance(effective, APIWebSocketRoute):
            paths.append(effective.path)

    for route in app.routes:
        visit(route)
    return paths


def _routes_from_openapi(document: dict[str, Any]) -> dict[str, frozenset[str]]:
    http_methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
    routes = {
        canonicalize_path(path): frozenset(method.upper() for method in operations if method in http_methods)
        for path, operations in document["paths"].items()
    }
    for path in document.get("x-websocket-paths", ()):
        routes[canonicalize_path(path)] = frozenset({"WS"})
    return routes


@pytest.fixture(scope="module")
def scan_report() -> ScanReport:
    return scan_repository()


@pytest.fixture(scope="module")
def host_paths(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, frozenset[str]]]:
    documents = _load_host_openapi_documents(tmp_path_factory.mktemp("frontend_api_contract"))
    return {host: _routes_from_openapi(document) for host, document in documents.items()}


def _finding_key(origin: str, module: str, path: str) -> tuple[str, str, str]:
    return (origin, module, path)


def _whitelist_keys() -> set[tuple[str, str, str]]:
    return {_finding_key(entry.origin, entry.module, entry.path) for entry in GAP_WHITELIST}


def _owners_for(finding: Finding) -> tuple[str, ...]:
    overrides = PREFIX_HOST_MAP.get(finding.module)
    if overrides:
        for prefix, hosts in sorted(overrides, key=lambda item: len(item[0]), reverse=True):
            if finding.path.startswith(prefix):
                return hosts
        return ()
    return MODULE_HOST_MAP.get(finding.module, ())


def _missing_paths(
    findings: list[Finding],
    openapi_paths: dict[str, dict[str, frozenset[str]]],
    *,
    by_owner: bool,
    whitelist: set[tuple[str, str, str]],
) -> list[Finding]:
    union_all: dict[str, set[str]] = {}
    for routes in openapi_paths.values():
        for path, methods in routes.items():
            union_all.setdefault(path, set()).update(methods)
    missing: list[Finding] = []
    for finding in findings:
        if _finding_key(finding.origin, finding.module, finding.path) in whitelist:
            continue
        if by_owner:
            owners = _owners_for(finding)
            if not owners:
                missing.append(finding)
                continue
            allowed: dict[str, set[str]] = {}
            for host in owners:
                for path, methods in openapi_paths[host].items():
                    allowed.setdefault(path, set()).update(methods)
            present = finding.path in allowed and (finding.method == "*" or finding.method in allowed[finding.path])
        else:
            present = finding.path in union_all and (finding.method == "*" or finding.method in union_all[finding.path])
        if not present:
            missing.append(finding)
    return missing


def _describe_missing(findings: list[Finding], host_paths: dict[str, dict[str, frozenset[str]]]) -> str:
    lines: list[str] = []
    for finding in findings:
        owners = _owners_for(finding)
        hits = [
            f"{host}({','.join(sorted(host_paths[host][finding.path]))})"
            for host in host_paths
            if finding.path in host_paths[host]
        ]
        lines.append(
            f"  [{finding.origin}] {finding.module}:{finding.line} {finding.method} {finding.path} "
            f"owners={owners or 'UNMAPPED'} hits={hits}"
        )
    return "\n".join(lines)


def _actual_failure_keys(
    report: ScanReport,
    host_paths: dict[str, dict[str, frozenset[str]]],
) -> set[tuple[str, str, str]]:
    empty_whitelist: set[tuple[str, str, str]] = set()
    layer1 = _missing_paths(report.findings, host_paths, by_owner=False, whitelist=empty_whitelist)
    layer2 = _missing_paths(report.findings, host_paths, by_owner=True, whitelist=empty_whitelist)
    return {_finding_key(finding.origin, finding.module, finding.path) for finding in [*layer1, *layer2]}


def test_scanner_extracts_quotes_templates_queries_constants_and_joins():
    source = "\n".join(
        [
            "const API_BASE = '/api/v1'",
            'const PAAS_BASE = "/paas"',
            "const ROOT = '/apps'",
            "const SUFFIX = '/overview'",
            "const regexIgnored = /\\/api\\/v1\\/regex-not-a-path/",
            "const embeddedIgnored = 'message /api/v1/not-at-start'",
            "// api.get('/api/v1/comment-ignored')",
            "/* api.get(`/api/v1/block-ignored/${id}`) */",
            "function demo(id: string, flag: boolean) {",
            "  const qs = flag ? `?q=${encodeURIComponent(id)}` : ''",
            "  const path = `/local/${encodeURIComponent(id)}?debug=${flag}`",
            "  const diagnostic = `/api/v1${path}`",
            '  const quotedDiagnostic = "/api/v1/double/quoted?trace=1"',
            "  api.get('/single')",
            "  api.post<{ items: Array<{ id: number }> }>(",
            '    "/double",',
            "    {},",
            "  )",
            "  api.get<{ ok: boolean }>(`/templates/${encodeURIComponent(id)}/detail${qs}`)",
            "  api.get(",
            "    `${PAAS_BASE}/config`",
            "  )",
            "  api.put(",
            "    ROOT +",
            "    SUFFIX",
            "  )",
            "  api.get(`/items${flag ? `?flag=${flag}` : ''}`)",
            "  api.get(`/local-query${toQueryString({ id })}`)",
            "  api.get(path)",
            "  fetchWithTimeout(`${API_BASE}/refresh/${id}`, { method: 'POST' })",
            "  return { diagnostic, quotedDiagnostic }",
            "}",
        ]
    )
    findings, dynamic_sites, explicit_seen, relative_seen = scan_source("frontend/src/api/synthetic.ts", source)
    assert dynamic_sites == []
    assert explicit_seen == 2
    explicit = {finding.path for finding in findings if finding.origin == "explicit_literal"}
    assert explicit == {"/api/v1/local/{param}", "/api/v1/double/quoted"}
    calls = {finding.path for finding in findings if finding.origin == "resolved_call"}
    assert calls == {
        "/api/v1/single",
        "/api/v1/double",
        "/api/v1/templates/{param}/detail",
        "/api/v1/paas/config",
        "/api/v1/apps/overview",
        "/api/v1/items",
        "/api/v1/local-query",
        "/api/v1/local/{param}",
        "/api/v1/refresh/{param}",
    }
    assert relative_seen == len(calls)
    refresh = next(finding for finding in findings if finding.path == "/api/v1/refresh/{param}")
    assert refresh.method == "POST"
    assert next(finding for finding in findings if finding.path == "/api/v1/single").method == "GET"
    assert all("?" not in finding.path for finding in findings)
    assert all("comment-ignored" not in finding.path for finding in findings)
    assert all("regex-not-a-path" not in finding.path for finding in findings)
    assert all("not-at-start" not in finding.path for finding in findings)


def test_scanner_reports_non_literal_dynamic_sites_instead_of_guessing():
    source = "\n".join(
        [
            "function bad(dynamicPath: string, dynamicPrefix: string, name: string) {",
            "  api.get(dynamicPath)",
            "  api.get(`${dynamicPrefix}/tail`)",
            "  api.get(`/joined${name}`)",
            "  api.get(`/ok/${name}`)",
            "  api.get('/literal/' + name)",
            "  api.fetchBlob(raw)",
            "}",
        ]
    )
    findings, dynamic_sites, explicit_seen, _relative_seen = scan_source("frontend/src/api/dynamic.ts", source)
    assert explicit_seen == 0
    assert [finding.path for finding in findings] == ["/api/v1/ok/{param}"]
    assert len(dynamic_sites) == 5
    reasons = "\n".join(site.reason for site in dynamic_sites)
    assert "unresolved identifier `dynamicPath`" in reasons
    assert "not a literal constant or complete parameter segment" in reasons
    assert "non-literal concatenation" in reasons
    assert all(site.symbol == "bad" for site in dynamic_sites)


def test_canonicalization_only_normalizes_parameter_placeholders():
    assert canonicalize_path("/api/v1/apps/{app_id}") == "/api/v1/apps/{param}"
    assert canonicalize_path("/api/v1/apps/me") != canonicalize_path("/api/v1/apps/{app_id}")
    assert canonicalize_path("/api/v1/a//b/") == "/api/v1/a//b/"
    assert canonicalize_path("/api/v1/wiki/{page_id}/versions/{version}") == ("/api/v1/wiki/{param}/versions/{param}")


def test_method_mismatch_is_a_real_contract_failure():
    routes = {"main": {"/api/v1/items": frozenset({"POST"})}}
    post = Finding("resolved_call", "synthetic.ts", 1, "/api/v1/items", "POST", "api.post")
    get = Finding("resolved_call", "synthetic.ts", 2, "/api/v1/items", "GET", "api.get")
    literal = Finding("explicit_literal", "synthetic.ts", 3, "/api/v1/items", "*", "literal")
    assert _missing_paths([post, literal], routes, by_owner=False, whitelist=set()) == []
    assert _missing_paths([get], routes, by_owner=False, whitelist=set()) == [get]


def test_repository_scan_is_nonempty_ts_and_vue_and_every_route_finding_is_mapped(scan_report):
    assert scan_report.scanned_files
    assert all(path.endswith((".ts", ".vue")) for path in scan_report.scanned_files)
    assert all(path.startswith("frontend/src/api/") for path in scan_report.scanned_files if path.endswith(".ts"))
    assert any(path.endswith(".vue") for path in scan_report.scanned_files)
    assert {spec.key for spec in HOST_SPECS} == {
        "main",
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
        "itsm_hub",
    }
    assert scan_report.findings
    assert any(finding.origin == "explicit_literal" for finding in scan_report.findings)
    assert any(finding.origin == "resolved_call" for finding in scan_report.findings)
    vue_dynamic = [site for site in scan_report.dynamic_sites if site.module.endswith(".vue")]
    assert len(vue_dynamic) == 3
    assert {finding.module for finding in DYNAMIC_ROUTE_CONTRACTS} == {site.module for site in vue_dynamic}
    request_modules = {finding.module for finding in scan_report.findings}
    assert request_modules <= set(MODULE_HOST_MAP)
    for module, hosts in MODULE_HOST_MAP.items():
        assert hosts, f"empty owner mapping for {module}"
        assert set(hosts) <= set(HOST_KEYS)
    for finding in scan_report.findings:
        owners = _owners_for(finding)
        assert owners, f"unmapped route: {finding.module}:{finding.line} {finding.path}"
        assert set(owners) <= set(HOST_KEYS)


def test_dynamic_call_sites_are_explicitly_registered_and_registry_has_no_stale_items(scan_report):
    registered = {
        (entry.module, entry.symbol, entry.callee, entry.expression): entry for entry in DYNAMIC_CALL_REGISTRY
    }
    observed = {(site.module, site.symbol, site.callee, site.expression): site for site in scan_report.dynamic_sites}
    missing = sorted(set(observed) - set(registered))
    stale = sorted(set(registered) - set(observed))
    assert not missing, f"unregistered dynamic call sites: {missing}"
    assert not stale, f"stale dynamic call registry entries: {stale}"
    for entry in DYNAMIC_CALL_REGISTRY:
        assert entry.expires > date.today(), f"expired dynamic registry entry: {entry}"
        assert entry.reason.strip() and entry.cleanup.strip()


def test_finite_dynamic_route_expansions_are_exact_and_keep_all_actions(scan_report):
    assert set(scan_report.finite_dynamic_keys) == set(FINITE_DYNAMIC_ROUTE_EXPANSIONS)
    expanded = {(finding.module, finding.line, finding.method, finding.path) for finding in scan_report.findings}
    for expansions in FINITE_DYNAMIC_ROUTE_EXPANSIONS.values():
        for finding in expansions:
            assert (finding.module, finding.line, finding.method, finding.path) in expanded


def test_gap_whitelist_entries_are_complete_unique_and_not_expired():
    keys = [_finding_key(entry.origin, entry.module, entry.path) for entry in GAP_WHITELIST]
    assert len(keys) == len(set(keys)), "duplicate gap whitelist entries"
    for entry in GAP_WHITELIST:
        assert entry.origin in {"explicit_literal", "resolved_call"}
        assert entry.module.startswith("frontend/src/") and entry.module.endswith((".ts", ".vue"))
        assert entry.path.startswith(API_BASE + "/")
        assert canonicalize_path(entry.path) == entry.path
        assert entry.expires > date.today(), f"expired whitelist entry: {entry}"
        assert entry.reason.strip(), f"whitelist reason missing: {entry}"
        assert entry.cleanup.strip(), f"whitelist cleanup plan missing: {entry}"


def test_layer1_explicit_api_v1_literals_exist_in_seven_host_union(scan_report, host_paths):
    explicit = [finding for finding in scan_report.findings if finding.origin == "explicit_literal"]
    assert explicit
    missing = _missing_paths(explicit, host_paths, by_owner=False, whitelist=_whitelist_keys())
    assert not missing, "explicit /api/v1 literal path drift:\n" + _describe_missing(missing, host_paths)


def test_layer1_resolved_api_calls_exist_in_seven_host_union(scan_report, host_paths):
    calls = [finding for finding in scan_report.findings if finding.origin == "resolved_call"]
    assert calls
    missing = _missing_paths(calls, host_paths, by_owner=False, whitelist=_whitelist_keys())
    assert not missing, "resolved API call path drift:\n" + _describe_missing(missing, host_paths)


def test_layer2_explicit_literals_exist_in_owned_or_allowed_hosts(scan_report, host_paths):
    explicit = [finding for finding in scan_report.findings if finding.origin == "explicit_literal"]
    missing = _missing_paths(explicit, host_paths, by_owner=True, whitelist=_whitelist_keys())
    assert not missing, "explicit literal host ownership drift:\n" + _describe_missing(missing, host_paths)


def test_layer2_resolved_calls_exist_in_owned_or_allowed_hosts(scan_report, host_paths):
    calls = [finding for finding in scan_report.findings if finding.origin == "resolved_call"]
    missing = _missing_paths(calls, host_paths, by_owner=True, whitelist=_whitelist_keys())
    assert not missing, "resolved call host ownership drift:\n" + _describe_missing(missing, host_paths)


def test_gap_whitelist_is_exactly_the_current_layer1_and_layer2_gap_set(scan_report, host_paths):
    whitelist = _whitelist_keys()
    actual = _actual_failure_keys(scan_report, host_paths)
    missing_entries = sorted(actual - whitelist)
    stale_entries = sorted(whitelist - actual)
    assert not missing_entries, f"real gaps missing from whitelist: {missing_entries}"
    assert not stale_entries, f"whitelist entries no longer needed: {stale_entries}"


def _route_digest(routes: set[tuple[str, str]] | frozenset[tuple[str, str]]) -> str:
    return hashlib.sha256("\n".join(f"{method} {path}" for method, path in sorted(routes)).encode()).hexdigest()


def _host_route_keys(host_paths: dict[str, dict[str, frozenset[str]]], host: str) -> set[tuple[str, str]]:
    return {(method, path) for path, methods in host_paths[host].items() for method in methods}


def test_c3_module_ownership_and_itsm_exclusive_prefixes():
    standalone_hosts = {
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
        "itsm_hub",
    }
    assert set(MODULE_HOST_MAP["frontend/src/api/itsm.ts"]) == standalone_hosts
    assert set(MODULE_HOST_MAP["frontend/src/api/client.ts"]) == standalone_hosts
    for module in (
        "frontend/src/api/itsmPortal.ts",
        "frontend/src/api/workflowCenter.ts",
        "frontend/src/api/notificationCenter.ts",
    ):
        assert MODULE_HOST_MAP[module] == ("itsm_hub",)
        for path in (
            "/api/v1/itsm/problems",
            "/api/v1/workflow/definitions",
            "/api/v1/notifications/subscriptions",
            "/api/v1/domain-events/outbox",
            "/api/v1/master-data/organizations",
        ):
            finding = Finding("resolved_call", module, 1, path, "GET", "fixture")
            assert _owners_for(finding) == ("itsm_hub",), (module, path)
    assert MODULE_HOST_MAP["frontend/src/api/aamIga.ts"] == ("aam_portal",)
    shared_inbox = Finding(
        "resolved_call", "frontend/src/api/itsm.ts", 1, "/api/v1/itsm/inbox", "GET", "fixture"
    )
    assert set(_owners_for(shared_inbox)) == standalone_hosts


def test_removed_route_allowlist_has_unique_unexpired_writes_and_cleanup():
    entries = ITSM_WRITE_REMOVALS
    keys = [(entry.host, entry.method, entry.path) for entry in entries]
    assert len(keys) == len(set(keys)) and len(keys) == 19
    for entry in entries:
        assert entry.host == "release_audit_hub"
        assert entry.method in {"POST", "PUT", "PATCH", "DELETE"}
        assert entry.path.startswith("/api/v1/itsm/")
        assert not (entry.method == "POST" and entry.path == "/api/v1/itsm/inbox/{item_id}/read")
        assert entry.expires > date.today(), f"expired planned route removal: {entry}"
        assert entry.reason.strip() and entry.cleanup.strip()


def test_resolved_openapi_diff_has_only_planned_release_audit_itsm_write_removals(host_paths):
    assert tuple(host_paths) == (*ROUND7_ROUTE_DIGESTS, "itsm_hub")
    removed = {(entry.method, canonicalize_path(entry.path)) for entry in ITSM_WRITE_REMOVALS}
    audit_current = _host_route_keys(host_paths, "release_audit_hub")
    assert not (removed & audit_current), (
        f"retired ITSM writes returned to release-audit: {sorted(removed & audit_current)}"
    )
    receipt = ("POST", "/api/v1/itsm/inbox/{param}/read")
    assert receipt in audit_current
    # Every non-allowlisted legacy ITSM route remains read-only shared surface.
    remaining_itsm = {route for route in audit_current if route[1].startswith("/api/v1/itsm")}
    assert len(remaining_itsm) == 9
    assert {method for method, _path in remaining_itsm if method != "GET"} == {"POST"}
    assert remaining_itsm - {receipt} == {route for route in remaining_itsm if route[0] == "GET"}
    normalized = audit_current | removed
    assert len(audit_current) == RELEASE_AUDIT_POST_MIGRATION_ROUTES
    assert _route_digest(normalized) == ROUND7_ROUTE_DIGESTS["release_audit_hub"]
    assert _route_digest(audit_current) == RELEASE_AUDIT_POST_MIGRATION_DIGEST
    for host, digest in ROUND7_ROUTE_DIGESTS.items():
        if host == "release_audit_hub":
            continue
        current = _host_route_keys(host_paths, host)
        if host == "aam_portal":
            # Stage A A-77 (v37): planned IGA additions live under the AAM-owned
            # /api/v1/aam/iga/ namespace. Everything outside it must still match
            # the Round 7 baseline digest, and the namespace itself may only be
            # served by the AAM host (IGA never joins the monolith's shared
            # aam_api_router).
            non_iga = {
                route for route in current if not route[1].startswith(AAM_IGA_PATH_PREFIX)
            }
            iga_routes = current - non_iga
            assert iga_routes, "planned AAM IGA additions missing from aam_portal"
            assert _route_digest(non_iga) == digest, (
                "unplanned aam_portal route drift outside the planned IGA namespace"
            )
        else:
            assert _route_digest(current) == digest, f"unplanned route drift (including any removal) on {host}"
            assert not any(path.startswith(AAM_IGA_PATH_PREFIX) for _method, path in current), (
                f"AAM IGA routes leaked to {host}"
            )
    itsm_routes = _host_route_keys(host_paths, "itsm_hub")
    assert removed <= itsm_routes, "ITSM authoritative writes missing from sixth host"
    for new_only_prefix in (
        "/api/v1/workflow/",
        "/api/v1/domain-events",
        "/api/v1/master-data",
    ):
        assert any(path.startswith(new_only_prefix) for _method, path in itsm_routes)
        for host in host_paths:
            if host == "itsm_hub":
                continue
            assert not any(path.startswith(new_only_prefix) for _method, path in _host_route_keys(host_paths, host)), (
                host,
                new_only_prefix,
            )
    # The monolith retains its older personal-notification endpoints under
    # /api/v1/notifications; Stage A's notification-center routes are distinct
    # subpaths and must exist only on itsm_hub.
    for new_notification_path in (
        "/api/v1/notifications/subscriptions",
        "/api/v1/notifications/preferences",
        "/api/v1/notifications/on-call",
        "/api/v1/notifications/deliveries",
        "/api/v1/notifications/digests",
    ):
        assert any(path == new_notification_path for _method, path in itsm_routes)
        for host in host_paths:
            if host == "itsm_hub":
                continue
            assert not any(
                path == new_notification_path for _method, path in _host_route_keys(host_paths, host)
            ), (host, new_notification_path)
    mvp_problem_routes = {
        route for route in itsm_routes if route[1].startswith("/api/v1/itsm/problems")
    }
    assert mvp_problem_routes, "D-89 ITSM MVP routes missing from sixth host"


if __name__ == "__main__":  # pragma: no cover - diagnostic helper
    report = scan_repository()
    print(f"files={len(report.scanned_files)} explicit_seen={report.explicit_literals_seen}")
    print(f"resolved_calls={report.relative_calls_seen} dynamic={len(report.dynamic_sites)}")
    for finding in sorted(report.findings, key=lambda item: (item.origin, item.module, item.line, item.path)):
        print(f"{finding.origin:16} {finding.module}:{finding.line} {finding.method:6} {finding.path}")
    for site in report.dynamic_sites:
        print(f"DYNAMIC {site.module}:{site.line} {site.symbol}/{site.callee} {site.expression!r} => {site.reason}")
