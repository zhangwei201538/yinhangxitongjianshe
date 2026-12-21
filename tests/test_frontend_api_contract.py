"""D-59 / C4: frontend API TypeScript routes must exist in the owning FastAPI OpenAPI.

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

Only ``frontend/src/api/**/*.ts`` files are read. Vue files are not scan sources.
OpenAPI is generated directly from the six app objects (no TestClient startup,
no lifespan DB seeding, no HTTP requests, no repository writes).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
API_DIR = ROOT / "frontend" / "src" / "api"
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
                while self.pos < self.length and (
                    self.source[self.pos].isalnum() or self.source[self.pos] in ".xX_"
                ):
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
            model.decls.setdefault(name, []).append(
                VarDecl(name, name_idx, init_start, init_end, scope_end, depths[i])
            )
        return model

    def resolve(self, name: str, use_pos: int) -> VarDecl | None:
        candidates = [
            decl
            for decl in self.decls.get(name, ())
            if decl.name_idx < use_pos < decl.scope_end
        ]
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
                if close_idx == len(work) - 1 and work[2].value == "toString" and work[0].value in {
                    "qs",
                    "params",
                    "searchParams",
                    "usp",
                }:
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


def canonicalize_path(path: str) -> str:
    """Canonicalize OpenAPI/frontend placeholders without merging distinct routes."""
    return _PARAM_RE.sub(PARAM_SEGMENT, path)


def _first_argument(tokens: list[Token], open_paren_idx: int) -> tuple[list[Token], int]:
    depth = 0
    start = open_paren_idx + 1
    for j in range(start, len(tokens)):
        val = tokens[j].value
        if val in {"(", "[", "{"}:
            depth += 1
        elif val in {")", "]", "}"}:
            if val == ")" and depth == 0:
                return tokens[start:j], j
            depth -= 1
        elif val == "," and depth == 0:
            return tokens[start:j], j
    return [], len(tokens) - 1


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


_API_METHODS = {"get", "post", "put", "patch", "del", "postFormData", "download", "text", "openWs"}
_METHOD_NAMES = {
    "get": "GET",
    "post": "POST",
    "put": "PUT",
    "patch": "PATCH",
    "del": "DELETE",
    "postFormData": "POST",
    "download": "GET",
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
        raw_text = tok.value if tok.kind == "string" else "".join(
            part if isinstance(part, str) else "${" + part.text + "}" for part in tok.value
        )
        is_prefixed_template = (
            tok.kind == "template"
            and len(tok.value) > 1
            and isinstance(tok.value[0], str)
            and tok.value[0] == API_BASE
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
        arg_tokens, _end = _first_argument(tokens, open_idx)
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
            elif callee == "api.download":
                full_path = raw_path if raw_path.startswith("/api/") else f"{API_BASE}{raw_path}"
            else:
                full_path = f"{API_BASE}{raw_path}"
        else:
            full_path = raw_path
        if not full_path.startswith(API_BASE + "/"):
            continue
        relative_seen += 1
        path = canonicalize_path(full_path)
        findings.append(Finding("resolved_call", module, tok.line, path, method, expr_text))

    return findings, dynamic_sites, explicit_seen, relative_seen


def scan_repository(api_dir: Path = API_DIR) -> ScanReport:
    files = sorted(api_dir.rglob("*.ts"))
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
    return ScanReport(tuple(modules), findings, dynamic_sites, explicit_seen, relative_seen)


# ---------------------------------------------------------------------------
# Module -> authoritative/allowed hosts (maintenance table)
# ---------------------------------------------------------------------------

# Maintenance rule: any new/changed frontend/src/api module with a path-bearing
# helper must be added here in the same change, cross-checked against
# docs/FRONTEND_ROUTE_MAP.md and the real router mounts in each *_hub/main.py.
# A single-host tuple is asserted against that exact host. A shared module lists
# every host allowed to serve it; layer 2 then requires the route in the union of
# those hosts, and the delivery report shows the per-host distribution. The legacy
# monolith is covered by the layer-1 six-host union; standalone host ownership is
# checked here.
MODULE_HOST_MAP: dict[str, tuple[str, ...]] = {
    "frontend/src/api/aamPortal.ts": ("aam_portal",),
    # client.ts carries the shared auth refresh/ws-ticket/download-ticket paths;
    # every standalone host mounts auth.router.
    "frontend/src/api/client.ts": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
    ),
    "frontend/src/api/infraOps.ts": ("infra_ops",),
    # ITSM router and the shared inbox drawer are mounted/used by every standalone host.
    "frontend/src/api/itsm.ts": (
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
    ),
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
    "frontend/src/api/platform/wiki.ts": ("obs_collab",),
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
    "frontend/src/api/round3Subsystems.ts": (
        ("/api/v1/obs-collab/", ("obs_collab",)),
        ("/api/v1/compliance/", ("release_audit_hub",)),
        ("/api/v1/portal/", ("infra_ops", "obs_collab")),
        ("/api/v1/dr-bcm/", ("infra_ops",)),
        ("/api/v1/pam/", ("infra_ops", "release_audit_hub")),
        ("/api/v1/ssh/", ("infra_ops",)),
        ("/api/v1/cmdb/", ("infra_ops", "obs_collab")),
        ("/api/v1/finops/", ("infra_ops",)),
    ),
}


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


# First-run baseline (2026-12-21): 4 real missing paths, all from relative API
# calls. Every entry carries an expiry date comment and an actionable cleanup plan.
# Adding an entry here is the only accepted way to keep a real gap from failing.
GAP_WHITELIST: tuple[GapEntry, ...] = (
    # expires: 2027-03-31 | 清理计划: 后端补 DELETE /permissions/{id} 或前端改用 grants/{id}/revoke 后删除
    GapEntry(
        origin="resolved_call",
        module="frontend/src/api/platform/apps.ts",
        path="/api/v1/permissions/{param}",
        expires=date(2027, 3, 31),
        reason=(
            "revokePermission() 调 DELETE /permissions/{permId}；"
            "后端仅有 POST /permissions/grants/{grant_id}/revoke"
        ),
        cleanup=(
            "与后端权限归属方确认撤销契约：前端迁到既有 grants/{grant_id}/revoke，"
            "或后端补 DELETE 路由；随后移除本条目"
        ),
    ),
    # expires: 2027-03-31 | 清理计划: 对齐 @ 提及候选人接口后删除
    GapEntry(
        origin="resolved_call",
        module="frontend/src/api/platform/collab.ts",
        path="/api/v1/collaborations/mention-candidates",
        expires=date(2027, 3, 31),
        reason=(
            "listCollaborationMentionCandidates() 调 GET /collaborations/mention-candidates；"
            "当前六宿主 OpenAPI 均无此路径"
        ),
        cleanup=(
            "核对后端 @ 提及候选人契约：若接口已改名/合并则修改前端 helper，"
            "否则补路由并加测试；随后移除本条目"
        ),
    ),
    # expires: 2027-03-31 | 清理计划: 附件上传契约对齐后删除
    GapEntry(
        origin="resolved_call",
        module="frontend/src/api/platform/wiki.ts",
        path="/api/v1/wiki/attachments/upload",
        expires=date(2027, 3, 31),
        reason=(
            "uploadWikiAttachment() 调 POST /wiki/attachments/upload?app_id=...；"
            "当前后端仅有页面图片上传 /wiki/{page_id}/images"
        ),
        cleanup=(
            "确认 Wiki 附件上传需求：补受控附件上传端点或让前端改走已支持的附件接口，"
            "并更新 API 测试；随后移除本条目"
        ),
    ),
    # expires: 2027-03-31 | 清理计划: 复用 versions/{version}/restore 或补回旧 rollback 路由后删除
    GapEntry(
        origin="resolved_call",
        module="frontend/src/api/platform/wiki.ts",
        path="/api/v1/wiki/{param}/rollback/{param}",
        expires=date(2027, 3, 31),
        reason=(
            "rollbackWikiVersion() 调 POST /wiki/{pageId}/rollback/{version}；"
            "后端实际契约为 POST /wiki/{page_id}/versions/{version}/restore"
        ),
        cleanup=(
            "优先让 rollbackWikiVersion() 复用既有 versions/{version}/restore；"
            "若确有旧协议消费者则补兼容路由；随后移除本条目"
        ),
    ),
)


# ---------------------------------------------------------------------------
# Contract fixtures and assertions
# ---------------------------------------------------------------------------


def _load_host_openapi_paths(tmp_path: Path) -> dict[str, frozenset[str]]:
    """Build all six OpenAPI path sets directly from app objects.

    Importing these modules and calling app.openapi() does not enter lifespan, so
    there is no DB initialization/seeding, subprocess, network I/O or repo write.
    The infra/obs factories receive a throw-away tmp dist path so static hosting
    registration stays isolated from frontend build outputs.
    """
    from backend.aam_portal.main import app as aam_app
    from backend.dev_release_hub.main import app as dev_release_app
    from backend.infra_ops.main import create_infra_app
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
    }
    return {
        host: frozenset(canonicalize_path(path) for path in app.openapi()["paths"].keys())
        for host, app in apps.items()
    }


@pytest.fixture(scope="module")
def scan_report() -> ScanReport:
    return scan_repository()


@pytest.fixture(scope="module")
def host_paths(tmp_path_factory: pytest.TempPathFactory) -> dict[str, frozenset[str]]:
    return _load_host_openapi_paths(tmp_path_factory.mktemp("frontend_api_contract"))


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
    openapi_paths: dict[str, frozenset[str]],
    *,
    by_owner: bool,
    whitelist: set[tuple[str, str, str]],
) -> list[Finding]:
    union_all = set().union(*openapi_paths.values())
    missing: list[Finding] = []
    for finding in findings:
        if _finding_key(finding.origin, finding.module, finding.path) in whitelist:
            continue
        if by_owner:
            owners = _owners_for(finding)
            if not owners:
                missing.append(finding)
                continue
            allowed = set().union(*(openapi_paths[host] for host in owners))
            present = finding.path in allowed
        else:
            present = finding.path in union_all
        if not present:
            missing.append(finding)
    return missing


def _describe_missing(findings: list[Finding], host_paths: dict[str, frozenset[str]]) -> str:
    lines: list[str] = []
    for finding in findings:
        owners = _owners_for(finding)
        hits = [host for host in host_paths if finding.path in host_paths[host]]
        lines.append(
            f"  [{finding.origin}] {finding.module}:{finding.line} {finding.path} "
            f"owners={owners or 'UNMAPPED'} hits={hits}"
        )
    return "\n".join(lines)


def _actual_failure_keys(
    report: ScanReport,
    host_paths: dict[str, frozenset[str]],
) -> set[tuple[str, str, str]]:
    empty_whitelist: set[tuple[str, str, str]] = set()
    layer1 = _missing_paths(report.findings, host_paths, by_owner=False, whitelist=empty_whitelist)
    layer2 = _missing_paths(report.findings, host_paths, by_owner=True, whitelist=empty_whitelist)
    return {
        _finding_key(finding.origin, finding.module, finding.path)
        for finding in [*layer1, *layer2]
    }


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
    findings, dynamic_sites, explicit_seen, relative_seen = scan_source(
        "frontend/src/api/synthetic.ts", source
    )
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
            "}",
        ]
    )
    findings, dynamic_sites, explicit_seen, _relative_seen = scan_source(
        "frontend/src/api/dynamic.ts", source
    )
    assert explicit_seen == 0
    assert [finding.path for finding in findings] == ["/api/v1/ok/{param}"]
    assert len(dynamic_sites) == 4
    reasons = "\n".join(site.reason for site in dynamic_sites)
    assert "unresolved identifier `dynamicPath`" in reasons
    assert "not a literal constant or complete parameter segment" in reasons
    assert "non-literal concatenation" in reasons
    assert all(site.symbol == "bad" for site in dynamic_sites)


def test_canonicalization_only_normalizes_parameter_placeholders():
    assert canonicalize_path("/api/v1/apps/{app_id}") == "/api/v1/apps/{param}"
    assert canonicalize_path("/api/v1/apps/me") != canonicalize_path("/api/v1/apps/{app_id}")
    assert canonicalize_path("/api/v1/a//b/") == "/api/v1/a//b/"
    assert canonicalize_path("/api/v1/wiki/{page_id}/versions/{version}") == (
        "/api/v1/wiki/{param}/versions/{param}"
    )


def test_repository_scan_is_nonempty_ts_only_and_every_route_finding_is_mapped(scan_report):
    assert scan_report.scanned_files
    assert all(path.endswith(".ts") for path in scan_report.scanned_files)
    assert all(path.startswith("frontend/src/api/") for path in scan_report.scanned_files)
    assert not any(path.endswith(".vue") for path in scan_report.scanned_files)
    assert {spec.key for spec in HOST_SPECS} == {
        "main",
        "aam_portal",
        "dev_release_hub",
        "release_audit_hub",
        "infra_ops",
        "obs_collab",
    }
    assert scan_report.findings
    assert any(finding.origin == "explicit_literal" for finding in scan_report.findings)
    assert any(finding.origin == "resolved_call" for finding in scan_report.findings)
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
        (entry.module, entry.symbol, entry.callee, entry.expression): entry
        for entry in DYNAMIC_CALL_REGISTRY
    }
    observed = {
        (site.module, site.symbol, site.callee, site.expression): site
        for site in scan_report.dynamic_sites
    }
    missing = sorted(set(observed) - set(registered))
    stale = sorted(set(registered) - set(observed))
    assert not missing, f"unregistered dynamic call sites: {missing}"
    assert not stale, f"stale dynamic call registry entries: {stale}"
    for entry in DYNAMIC_CALL_REGISTRY:
        assert entry.expires > date.today(), f"expired dynamic registry entry: {entry}"
        assert entry.reason.strip() and entry.cleanup.strip()


def test_gap_whitelist_entries_are_complete_unique_and_not_expired():
    keys = [_finding_key(entry.origin, entry.module, entry.path) for entry in GAP_WHITELIST]
    assert len(keys) == len(set(keys)), "duplicate gap whitelist entries"
    for entry in GAP_WHITELIST:
        assert entry.origin in {"explicit_literal", "resolved_call"}
        assert entry.module.startswith("frontend/src/api/") and entry.module.endswith(".ts")
        assert entry.path.startswith(API_BASE + "/")
        assert canonicalize_path(entry.path) == entry.path
        assert entry.expires > date.today(), f"expired whitelist entry: {entry}"
        assert entry.reason.strip(), f"whitelist reason missing: {entry}"
        assert entry.cleanup.strip(), f"whitelist cleanup plan missing: {entry}"


def test_layer1_explicit_api_v1_literals_exist_in_six_host_union(scan_report, host_paths):
    explicit = [finding for finding in scan_report.findings if finding.origin == "explicit_literal"]
    assert explicit
    missing = _missing_paths(explicit, host_paths, by_owner=False, whitelist=_whitelist_keys())
    assert not missing, "explicit /api/v1 literal path drift:\n" + _describe_missing(missing, host_paths)


def test_layer1_resolved_api_calls_exist_in_six_host_union(scan_report, host_paths):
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


if __name__ == "__main__":  # pragma: no cover - diagnostic helper
    report = scan_repository()
    print(f"files={len(report.scanned_files)} explicit_seen={report.explicit_literals_seen}")
    print(f"resolved_calls={report.relative_calls_seen} dynamic={len(report.dynamic_sites)}")
    for finding in sorted(report.findings, key=lambda item: (item.origin, item.module, item.line, item.path)):
        print(f"{finding.origin:16} {finding.module}:{finding.line} {finding.method:6} {finding.path}")
    for site in report.dynamic_sites:
        print(f"DYNAMIC {site.module}:{site.line} {site.symbol}/{site.callee} {site.expression!r} => {site.reason}")
