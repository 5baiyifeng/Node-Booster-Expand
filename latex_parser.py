# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""LaTeX math -> Node-Booster math expression.

This module is deliberately free of ``bpy`` imports so it can be unit-tested
with any Python interpreter.  The emitter produces the exact dialect understood
by Node-Booster's *Math Expression* / *Vector Expression* nodes:

* ``+ - * / ** %`` and parentheses only.
* variable names are ``[A-Za-z][A-Za-z0-9]*`` (Node-Booster accepts these).
* ``π`` is Node-Booster's pi constant (it replaces it with 3.1415927).
* vector literals are ``[x,y,z]``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class LatexError(Exception):
    """A human readable LaTeX parsing error."""

    def __init__(self, message: str, position: Optional[int] = None, source: str = ""):
        self.message = message
        self.position = position
        self.source = source
        super().__init__(self.display_message())

    def display_message(self) -> str:
        if self.position is None:
            return self.message
        # positions are 0-based character offsets in the normalized source.
        return f"第 {self.position + 1} 个字符附近：{self.message}"


# ---------------------------------------------------------------------------
# AST
# ---------------------------------------------------------------------------


class Node:
    """Base class for the tiny math AST."""


@dataclass(frozen=True)
class Number(Node):
    value: str


@dataclass(frozen=True)
class Variable(Node):
    name: str
    display: str = ""
    vector: bool = False


@dataclass(frozen=True)
class Constant(Node):
    symbol: str


@dataclass(frozen=True)
class Unary(Node):
    op: str
    operand: Node


@dataclass(frozen=True)
class Binary(Node):
    op: str
    left: Node
    right: Node


@dataclass(frozen=True)
class Function(Node):
    name: str
    args: tuple[Node, ...]


@dataclass(frozen=True)
class Vector(Node):
    items: tuple[Node, ...]


# ---------------------------------------------------------------------------
# Reference dialect data
# ---------------------------------------------------------------------------


# Node-Booster's nodesetter.py math functions.  Keep this list conservative:
# anything not understood here is rejected with a useful message instead of
# producing an expression the reference plugin cannot evaluate.
FUNCTION_ARITY: dict[str, tuple[int, ...]] = {
    "sin": (1,),
    "cos": (1,),
    "tan": (1,),
    "asin": (1,),
    "acos": (1,),
    "atan": (1,),
    "sinh": (1,),
    "cosh": (1,),
    "tanh": (1,),
    "log": (1, 2),
    "exp": (1,),
    "sqrt": (1,),
    "abs": (1,),
    "floor": (1,),
    "ceil": (1,),
    "round": (1,),
    "trunc": (1,),
    "frac": (1,),
    "min": (2, 3, 4, 5, 6, 7, 8),
    "max": (2, 3, 4, 5, 6, 7, 8),
    "lerp": (3,),
    "mix": (3,),
    "clamp": (3,),
    "smin": (3,),
    "smax": (3,),
    "mod": (2,),
}

FUNCTION_ALIASES: dict[str, str] = {
    "arcsin": "asin",
    "arccos": "acos",
    "arctan": "atan",
    "ln": "log",
    "lg": "log",
    "abs": "abs",
}

# LaTeX command -> Node-Booster function name.
LATEX_FUNCTIONS: dict[str, str] = {
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "cot": "cot",
    "sec": "sec",
    "csc": "csc",
    "arcsin": "asin",
    "arccos": "acos",
    "arctan": "atan",
    "asin": "asin",
    "acos": "acos",
    "atan": "atan",
    "sinh": "sinh",
    "cosh": "cosh",
    "tanh": "tanh",
    "ln": "log",
    "log": "log",
    "exp": "exp",
    "min": "min",
    "max": "max",
    "smin": "smin",
    "smax": "smax",
    "floor": "floor",
    "ceil": "ceil",
    "round": "round",
    "trunc": "trunc",
    "frac": "frac",
    "mod": "mod",
    "bmod": "mod",
    "pmod": "mod",
    "abs": "abs",
}

# Bare ASCII function names are accepted for convenience ("sin(x)").
BARE_FUNCTIONS = set(LATEX_FUNCTIONS) | {"arcsin", "arccos", "arctan", "ln", "lg"}

# Greek commands -> (Node-Booster variable name, display symbol).
GREEK: dict[str, tuple[str, str]] = {
    "alpha": ("alpha", "α"),
    "beta": ("beta", "β"),
    "gamma": ("gamma", "γ"),
    "delta": ("delta", "δ"),
    "epsilon": ("epsilon", "ε"),
    "varepsilon": ("epsilon", "ε"),
    "zeta": ("zeta", "ζ"),
    "eta": ("eta", "η"),
    "theta": ("theta", "θ"),
    "vartheta": ("theta", "θ"),
    "iota": ("iota", "ι"),
    "kappa": ("kappa", "κ"),
    "lambda": ("lam", "λ"),
    "mu": ("mu", "μ"),
    "nu": ("nu", "ν"),
    "xi": ("xi", "ξ"),
    "omicron": ("omicron", "ο"),
    "pi": ("__PI__", "π"),
    "varpi": ("pi", "ϖ"),
    "rho": ("rho", "ρ"),
    "varrho": ("rho", "ϱ"),
    "sigma": ("sigma", "σ"),
    "varsigma": ("sigma", "ς"),
    "tau": ("tau", "τ"),
    "upsilon": ("upsilon", "υ"),
    "phi": ("phi", "φ"),
    "varphi": ("phi", "φ"),
    "chi": ("chi", "χ"),
    "psi": ("psi", "ψ"),
    "omega": ("omega", "ω"),
    "Gamma": ("Gamma", "Γ"),
    "Delta": ("Delta", "Δ"),
    "Theta": ("Theta", "Θ"),
    "Lambda": ("Lam", "Λ"),
    "Xi": ("Xi", "Ξ"),
    "Pi": ("Pi", "Π"),
    "Sigma": ("Sigma", "Σ"),
    "Upsilon": ("Upsilon", "Υ"),
    "Phi": ("Phi", "Φ"),
    "Psi": ("Psi", "Ψ"),
    "Omega": ("Omega", "Ω"),
    "ell": ("l", "ℓ"),
    "hbar": ("hbar", "ℏ"),
    "partial": ("partial", "∂"),
    "nabla": ("nabla", "∇"),
}

UNICODE_GREEK: dict[str, tuple[str, str]] = {
    "α": ("alpha", "α"),
    "β": ("beta", "β"),
    "γ": ("gamma", "γ"),
    "δ": ("delta", "δ"),
    "ε": ("epsilon", "ε"),
    "ζ": ("zeta", "ζ"),
    "η": ("eta", "η"),
    "θ": ("theta", "θ"),
    "ι": ("iota", "ι"),
    "κ": ("kappa", "κ"),
    "λ": ("lam", "λ"),
    "μ": ("mu", "μ"),
    "ν": ("nu", "ν"),
    "ξ": ("xi", "ξ"),
    "π": ("__PI__", "π"),
    "ρ": ("rho", "ρ"),
    "σ": ("sigma", "σ"),
    "τ": ("tau", "τ"),
    "υ": ("upsilon", "υ"),
    "φ": ("phi", "φ"),
    "χ": ("chi", "χ"),
    "ψ": ("psi", "ψ"),
    "ω": ("omega", "ω"),
    "Γ": ("Gamma", "Γ"),
    "Δ": ("Delta", "Δ"),
    "Θ": ("Theta", "Θ"),
    "Λ": ("Lam", "Λ"),
    "Ξ": ("Xi", "Ξ"),
    "Π": ("Pi", "Π"),
    "Σ": ("Sigma", "Σ"),
    "Υ": ("Upsilon", "Υ"),
    "Φ": ("Phi", "Φ"),
    "Ψ": ("Psi", "Ψ"),
    "Ω": ("Omega", "Ω"),
    "ℓ": ("l", "ℓ"),
    "ℏ": ("hbar", "ℏ"),
}

# Python keywords cannot be parsed as ast.Name by the reference plugin.
PY_KEYWORDS = {
    "False", "None", "True", "and", "as", "assert", "async", "await",
    "break", "class", "continue", "def", "del", "elif", "else", "except",
    "finally", "for", "from", "global", "if", "import", "in", "is",
    "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try",
    "while", "with", "yield",
}

SAFE_NAME_OVERRIDES = {"lambda": "lam"}

# Names Node-Booster reserves for functions / vector helpers.  A pinned
# variable with one of these names would make the reference parser raise
# "Variable is Taken", so we suffix it instead.
RESERVED_TARGET_NAMES = set(FUNCTION_ARITY) | {
    "latex", "parameter", "vec", "getx", "gety", "getz",
    "cross", "dot", "project", "faceforward", "reflect", "refract",
    "distance", "normalize", "length", "vectocolor", "vectorot",
    "sepaxyz", "combixyz", "roteuler", "rotaxis", "sepacolor", "combicolor",
    "separot", "combirot", "sepamatrix", "combimatrix",
    "rad", "deg", "radians", "degrees",
    "wrap", "snap", "pingpong", "floormod", "floordiv",
    "iseq", "isuneq", "isless", "islesseq", "isgreater", "isgreatereq",
    "booland", "boolor", "boolnot", "alleq", "mix", "clampauto",
    "mapl", "mapst", "mapsmo", "mapsmoo", "switchbool", "switchint",
    "switchfloat", "switchvec", "switchcol", "switchmat",
    "randbool", "randint", "randfloat", "randvec", "noise",
}

SUPERSCRIPTS = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
}
SUPERSCRIPT_BACK = {v: k for k, v in SUPERSCRIPTS.items()}

VECTOR_COMPONENTS = ("x", "y", "z")


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    pos: int


SKIP_COMMANDS = {
    "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle",
    "quad", "qquad", "limits", "nolimits", "left", "right",
    "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
    "biggl", "biggr", "Biggl", "Biggr", "middle",
}

SPACING_COMMANDS = {",", ";", ":", "!", " ", "enspace", "thinspace", "medspace", "thickspace"}

UNSUPPORTED_COMMANDS = {
    "int": "不支持积分符号 \\int",
    "iint": "不支持积分符号 \\iint",
    "iiint": "不支持积分符号 \\iiint",
    "oint": "不支持积分符号 \\oint",
    "sum": "不支持求和符号 \\sum",
    "prod": "不支持连乘符号 \\prod",
    "lim": "不支持极限符号 \\lim",
    "infty": "不支持无穷符号 \\infty",
    "pm": "不支持正负号 \\pm，请拆成两个公式",
    "mp": "不支持负正号 \\mp",
    "begin": "不支持 LaTeX 环境（\\begin）",
    "end": "不支持 LaTeX 环境（\\end）",
    "over": "请使用 \\frac{分子}{分母}，不支持 \\over",
    "binom": "不支持组合数 \\binom",
    "matrix": "不支持矩阵",
    "pmatrix": "不支持矩阵",
    "bmatrix": "不支持矩阵",
    "cases": "不支持分段函数 cases",
}

ACCENT_COMMANDS = {
    "hat", "widehat", "bar", "overline", "underline", "tilde", "widetilde",
    "dot", "ddot", "dddot", "vec", "overrightarrow", "overleftarrow",
    "breve", "check", "acute", "grave",
}


def _strip_wrappers(text: str) -> str:
    """Remove presentation-only LaTeX commands, keeping the math."""

    text = text.replace("−", "-").replace("–", "-").replace("—", "-")
    text = text.replace("×", "*").replace("·", "*").replace("÷", "/")
    text = text.replace("⁄", "/")
    text = text.replace("$", "")
    text = text.replace("\\left.", "").replace("\\right.", "")
    text = text.replace("\\[", "").replace("\\]", "")
    text = text.replace("\\(", "").replace("\\)", "")
    # comments (an escaped \% is the modulo operator, not a comment)
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    # sizing / style commands
    text = re.sub(
        r"\\(?:left|right|bigl|bigr|Bigl|Bigr|big|Big|bigg|Bigg|biggl|biggr|"
        r"Biggl|Biggr|middle|displaystyle|textstyle|scriptstyle|"
        r"scriptscriptstyle|limits|nolimits)\b",
        "",
        text,
    )
    text = re.sub(r"\\(?:quad|qquad|enspace|thinspace|medspace|thickspace)\b", " ", text)
    text = re.sub(r"\\[,;:!]", " ", text)
    text = text.replace("~", " ")
    return text


def tokenize(source: str) -> list[Token]:
    text = _strip_wrappers(source)
    tokens: list[Token] = []
    i = 0
    n = len(text)

    def add(kind: str, value: str, pos: int) -> None:
        tokens.append(Token(kind, value, pos))

    while i < n:
        ch = text[i]

        if ch.isspace():
            i += 1
            continue

        if ch == "\\":
            if i + 1 >= n:
                raise LatexError("公式以反斜杠结尾", i, source)
            nxt = text[i + 1]
            if nxt.isalpha():
                j = i + 2
                while j < n and text[j].isalpha():
                    j += 1
                name = text[i + 1:j]
                # \operatorname*{...}
                if name == "operatorname" and j < n and text[j] == "*":
                    j += 1
                if name in SPACING_COMMANDS:
                    i = j
                    continue
                if name in SKIP_COMMANDS:
                    i = j
                    continue
                if name in UNSUPPORTED_COMMANDS:
                    raise LatexError(UNSUPPORTED_COMMANDS[name], i, source)
                if name in {"cdot", "times", "ast"}:
                    add("OP", "*", i)
                    i = j
                    continue
                if name == "div":
                    add("OP", "/", i)
                    i = j
                    continue
                if name in {"bmod", "mod"}:
                    add("OP", "%", i)
                    i = j
                    continue
                add("CMD", name, i)
                i = j
                continue
            # escaped single character
            if nxt == "\\":
                raise LatexError("不支持换行 \\\\", i, source)
            if nxt in "{}":
                add("LBRACE" if nxt == "{" else "RBRACE", nxt, i)
                i += 2
                continue
            if nxt == "%":
                add("OP", "%", i)
                i += 2
                continue
            if nxt in "_&":
                raise LatexError(f"不支持转义字符 \\{nxt}", i, source)
            # \, handled above; unknown escaped symbol is passed through
            add("OP", nxt, i)
            i += 2
            continue

        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            m = re.match(r"\d+(?:\.\d*)?|\.\d+", text[i:])
            assert m is not None
            raw = m.group(0)
            if raw.startswith("."):
                raw = "0" + raw
            if raw.endswith("."):
                raw = raw[:-1]
            add("NUMBER", raw, i)
            i += len(m.group(0))
            continue

        if ch.isalpha():
            # ASCII run: split into individual variables, unless it is a
            # known bare function name (sin, cos, ...).
            if ch.isascii():
                m = re.match(r"[A-Za-z]+", text[i:])
                assert m is not None
                run = m.group(0)
                if run in BARE_FUNCTIONS:
                    add("CMD", run, i)
                else:
                    for k, c in enumerate(run):
                        add("IDENT", c, i + k)
                i += len(run)
                continue
            # Unicode letters: Greek symbols and constants.
            if ch in UNICODE_GREEK:
                add("IDENT", ch, i)
                i += 1
                continue
            if ch in SUPERSCRIPTS:
                # handled below, but .isalpha() can be true for some glyphs
                pass
            raise LatexError(f"不支持的字符 '{ch}'", i, source)

        if ch in SUPERSCRIPTS:
            add("OP", "^", i)
            add("NUMBER", SUPERSCRIPTS[ch], i)
            i += 1
            continue

        if ch == "√":
            add("CMD", "sqrt", i)
            i += 1
            continue

        if ch in "+-*/^_%":
            add("OP", ch, i)
            i += 1
            continue

        if ch == "(":
            add("LPAREN", ch, i)
            i += 1
            continue
        if ch == ")":
            add("RPAREN", ch, i)
            i += 1
            continue
        if ch == "[":
            add("LBRACKET", ch, i)
            i += 1
            continue
        if ch == "]":
            add("RBRACKET", ch, i)
            i += 1
            continue
        if ch == "{":
            add("LBRACE", ch, i)
            i += 1
            continue
        if ch == "}":
            add("RBRACE", ch, i)
            i += 1
            continue
        if ch == ",":
            add("COMMA", ch, i)
            i += 1
            continue
        if ch == "|":
            add("BAR", ch, i)
            i += 1
            continue

        if ch in "=<>":
            raise LatexError("不支持比较/等号，Math Expression 只接受算术表达式", i, source)
        if ch in "∑∏∫∮∞":
            raise LatexError(f"不支持的数学符号 '{ch}'", i, source)

        raise LatexError(f"不支持的字符 '{ch}'", i, source)

    tokens.append(Token("EOF", "", n))
    return tokens


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class Parser:
    def __init__(self, source: str):
        self.source = source
        self.tokens = tokenize(source)
        self.i = 0
        self.warnings: list[str] = []
        self._bar_depth = 0

    # -- token helpers -------------------------------------------------
    def peek(self, offset: int = 0) -> Token:
        idx = min(self.i + offset, len(self.tokens) - 1)
        return self.tokens[idx]

    def advance(self) -> Token:
        tok = self.tokens[self.i]
        if tok.kind != "EOF":
            self.i += 1
        return tok

    def expect(self, kind: str, value: Optional[str] = None) -> Token:
        tok = self.peek()
        if tok.kind != kind or (value is not None and tok.value != value):
            expected = value if value is not None else kind
            raise LatexError(f"这里需要 '{expected}'，但遇到了 '{tok.value or tok.kind}'", tok.pos, self.source)
        return self.advance()

    def error(self, message: str, tok: Optional[Token] = None) -> None:
        tok = tok or self.peek()
        raise LatexError(message, tok.pos, self.source)

    # -- entry ---------------------------------------------------------
    def parse(self) -> Node:
        if self.peek().kind == "EOF":
            self.error("公式为空")
        node = self.parse_sum()
        if self.peek().kind != "EOF":
            self.error(f"表达式末尾有多余内容 '{self.peek().value}'")
        return node

    # -- precedence ----------------------------------------------------
    def parse_sum(self) -> Node:
        left = self.parse_term()
        while self.peek().kind == "OP" and self.peek().value in "+-":
            op = self.advance().value
            right = self.parse_term()
            left = Binary(op, left, right)
        return left

    def parse_term(self) -> Node:
        left = self.parse_unary()
        while True:
            tok = self.peek()
            if tok.kind == "OP" and tok.value in "*/%":
                op = self.advance().value
                right = self.parse_unary()
                left = Binary(op, left, right)
                continue
            if self.starts_factor(tok):
                right = self.parse_unary()
                left = Binary("*", left, right)
                continue
            return left

    def starts_factor(self, tok: Token) -> bool:
        # A '|' is only a factor when it opens an absolute-value group.  While
        # parsing inside |...| it must close the group instead.
        if tok.kind == "BAR":
            return self._bar_depth == 0
        return tok.kind in {"NUMBER", "IDENT", "CMD", "LPAREN", "LBRACE", "LBRACKET"}

    def parse_unary(self) -> Node:
        tok = self.peek()
        if tok.kind == "OP" and tok.value in "+-":
            op = self.advance().value
            operand = self.parse_unary()
            return Unary(op, operand)
        return self.parse_power()

    def parse_power(self) -> Node:
        base = self.parse_postfix()
        if self.peek().kind == "OP" and self.peek().value == "^":
            self.advance()
            exponent = self.parse_unary()
            return Binary("**", base, exponent)
        return base

    def parse_postfix(self) -> Node:
        node = self.parse_atom()
        while self.peek().kind == "OP" and self.peek().value == "_":
            node = self.parse_subscript(node)
        return node

    # -- atoms ---------------------------------------------------------
    def parse_atom(self) -> Node:
        tok = self.peek()

        if tok.kind == "NUMBER":
            self.advance()
            return Number(tok.value)

        if tok.kind == "IDENT":
            self.advance()
            if tok.value in UNICODE_GREEK:
                name, display = UNICODE_GREEK[tok.value]
                if name == "__PI__":
                    return Constant("π")
                return Variable(name, display)
            return Variable(tok.value, tok.value)

        if tok.kind == "CMD":
            return self.parse_command()

        if tok.kind == "LPAREN":
            self.advance()
            node = self.parse_sum()
            self.expect("RPAREN")
            return node

        if tok.kind == "LBRACE":
            self.advance()
            node = self.parse_sum()
            self.expect("RBRACE")
            return node

        if tok.kind == "LBRACKET":
            return self.parse_vector_literal()

        if tok.kind == "BAR":
            self.advance()
            self._bar_depth += 1
            try:
                node = self.parse_sum()
                self.expect("BAR")
            finally:
                self._bar_depth -= 1
            return Function("abs", (node,))

        if tok.kind == "OP" and tok.value in "*/%":
            self.error(f"运算符 '{tok.value}' 缺少左操作数")
        if tok.kind == "RBRACE":
            self.error("这里缺少表达式（遇到 '}'）")
        if tok.kind in {"RPAREN", "RBRACKET"}:
            self.error(f"这里缺少表达式（遇到 '{tok.value}'）")

        self.error(f"无法解析 '{tok.value or tok.kind}'")

    def parse_vector_literal(self) -> Node:
        open_tok = self.expect("LBRACKET")
        items: list[Node] = []
        if self.peek().kind == "RBRACKET":
            raise LatexError("空方括号 [] 不是有效表达式", open_tok.pos, self.source)
        items.append(self.parse_sum())
        while self.peek().kind == "COMMA":
            self.advance()
            items.append(self.parse_sum())
        self.expect("RBRACKET")
        if len(items) == 1:
            return items[0]
        if len(items) != 3:
            raise LatexError("向量字面量必须正好包含 3 个分量，例如 [x, y, z]", open_tok.pos, self.source)
        return Vector(tuple(items))

    # -- commands ------------------------------------------------------
    def parse_command(self) -> Node:
        tok = self.expect("CMD")
        name = tok.value

        if name in {"frac", "dfrac", "tfrac"}:
            # TeX reads one token per argument, so \frac12 means 1/2.  Our
            # tokenizer groups digits, so handle the two-digit shorthand here.
            nxt = self.peek()
            if nxt.kind == "NUMBER" and len(nxt.value) > 1:
                if len(nxt.value) != 2:
                    self.error("\\frac 的简写只支持两个单个数字，请改用 \\frac{分子}{分母}")
                self.advance()
                return Binary("/", Number(nxt.value[0]), Number(nxt.value[1]))
            numerator = self.parse_group_argument(name)
            denominator = self.parse_group_argument(name)
            return Binary("/", numerator, denominator)

        if name in {"sqrt", "cbrt"}:
            return self.parse_radical(name)

        if name == "operatorname":
            return self.parse_operatorname()

        if name in {"mathrm", "mathit", "mathbf", "mathsf", "mathtt", "text", "mbox"}:
            return self.parse_text_group(name)

        if name in GREEK:
            out_name, display = GREEK[name]
            if out_name == "__PI__":
                return Constant("π")
            if name == "partial":
                self.warnings.append("\\partial 按变量处理；LaTeX to Expression 不支持求导")
            return Variable(out_name, display)

        if name in ACCENT_COMMANDS:
            inner = self.parse_group_argument(name)
            if name == "vec" and isinstance(inner, Variable):
                self.warnings.append("\\vec 目前按标量变量处理；如需向量请使用 [x,y,z]")
                return Variable(inner.name, inner.display or inner.name, vector=True)
            return inner

        if name in LATEX_FUNCTIONS:
            return self.parse_latex_function(name)

        if name in {"vert", "lvert", "rvert", "lVert", "rVert", "Vert"}:
            self.advance() if self.peek().kind == "BAR" else None
            if self.peek().kind == "BAR":
                self.advance()
            node = self.parse_sum()
            if self.peek().kind == "BAR":
                self.advance()
            return Function("abs", (node,))

        if name in {"langle", "rangle"}:
            return self.parse_delimited_group("langle", "rangle")

        if name == "overline" or name == "underline":
            return self.parse_group_argument(name)

        self.error(f"未知的 LaTeX 命令 \\{name}", tok)

    def parse_radical(self, name: str) -> Node:
        if name == "cbrt":
            radicand = self.parse_group_argument(name)
            return Binary("**", radicand, Binary("/", Number("1"), Number("3")))

        index: Optional[Node] = None
        if self.peek().kind == "LBRACKET":
            self.advance()
            index = self.parse_sum()
            self.expect("RBRACKET")
        radicand = self.parse_group_argument(name)
        if index is None:
            return Function("sqrt", (radicand,))
        return Binary("**", radicand, Binary("/", Number("1"), index))

    def parse_operatorname(self) -> Node:
        raw_name, display_name = self.read_raw_group_text("operatorname")
        key = re.sub(r"[^A-Za-z]", "", raw_name)
        if not key:
            self.error("\\operatorname{} 需要一个函数名")
        mapped = LATEX_FUNCTIONS.get(key) or FUNCTION_ALIASES.get(key)
        if mapped is None and key in FUNCTION_ARITY:
            mapped = key
        if mapped is None:
            self.error(f"未知函数 \\operatorname{{{key}}}", self.peek(-1))
        return self.parse_named_function(mapped, display_name or key)

    def parse_text_group(self, command: str) -> Node:
        raw_name, display_name = self.read_raw_group_text(command)
        raw_key = re.sub(r"[^A-Za-z]", "", raw_name)
        if not raw_key:
            self.error(f"\\{command}{{}} 需要一个名称", self.peek(-1))
        # If the text names a known function and is followed by an argument,
        # treat it as a function call.  This makes \mathrm{sin}(x) work.
        if raw_key in LATEX_FUNCTIONS and self.starts_factor(self.peek()):
            return self.parse_named_function(LATEX_FUNCTIONS[raw_key], raw_key)
        name = sanitize_variable_name(raw_key)
        return Variable(name, display_name or name)

    def parse_named_function(self, func_name: str, display_name: str) -> Node:
        # Optional exponent immediately after the function name: \sin^2 x
        exponent: Optional[Node] = None
        if self.peek().kind == "OP" and self.peek().value == "^":
            self.advance()
            exponent = self.parse_unary()

        # Optional logarithm base: \log_{10}(x)
        base: Optional[Node] = None
        if func_name == "log" and self.peek().kind == "OP" and self.peek().value == "_":
            self.advance()
            raw, _disp = self.read_subscript_raw()
            if not raw or not re.fullmatch(r"\d+(?:\.\d+)?", raw):
                self.error("\\log 的下标只能是数字底数")
            base = Number(raw)

        args = self.parse_call_arguments(display_name)
        if func_name in {"cot", "sec", "csc"}:
            if len(args) != 1:
                self.error(f"函数 {display_name} 需要 1 个参数")
            trig = {"cot": "tan", "sec": "cos", "csc": "sin"}[func_name]
            node: Node = Binary("/", Number("1"), Function(trig, (args[0],)))
        else:
            if func_name not in FUNCTION_ARITY:
                self.error(f"函数 {display_name} 暂不支持")
            allowed = FUNCTION_ARITY[func_name]
            if len(args) not in allowed:
                arity = " 或 ".join(str(a) for a in allowed)
                self.error(f"函数 {display_name} 需要 {arity} 个参数，实际得到 {len(args)} 个")
            call_args = tuple(args)
            if base is not None:
                call_args = (args[0], base)
            node = Function(func_name, call_args)

        if exponent is not None:
            node = Binary("**", node, exponent)
        return node

    def parse_latex_function(self, command: str) -> Node:
        func_name = LATEX_FUNCTIONS[command]
        return self.parse_named_function(func_name, command)

    def parse_call_arguments(self, func_display: str) -> list[Node]:
        if self.peek().kind in {"LPAREN", "LBRACE"}:
            open_kind = self.peek().kind
            close_kind = "RPAREN" if open_kind == "LPAREN" else "RBRACE"
            self.advance()
            args: list[Node] = []
            if self.peek().kind == close_kind:
                self.error(f"函数 {func_display} 缺少参数")
            args.append(self.parse_sum())
            while self.peek().kind == "COMMA":
                self.advance()
                args.append(self.parse_sum())
            self.expect(close_kind)
            return args
        if self.peek().kind == "LBRACKET":
            # [a,b,c] as a single vector argument
            return [self.parse_vector_literal()]
        return [self.parse_function_argument()]

    def parse_function_argument(self) -> Node:
        tok = self.peek()
        if tok.kind in {"LPAREN", "LBRACE"}:
            return self.parse_group_argument("函数")
        if tok.kind == "NUMBER":
            # \sin 2x  ->  sin(2*x)
            return self.parse_term()
        if tok.kind == "OP" and tok.value in "+-":
            return self.parse_unary()
        if tok.kind in {"IDENT", "CMD", "BAR"}:
            return self.parse_power()
        self.error("函数缺少参数")

    def parse_group_argument(self, command: str) -> Node:
        tok = self.peek()
        if tok.kind == "LBRACE":
            self.advance()
            if self.peek().kind == "RBRACE":
                self.error(f"\\{command}{{}} 的参数为空")
            node = self.parse_sum()
            self.expect("RBRACE")
            return node
        if tok.kind == "LPAREN":
            self.advance()
            if self.peek().kind == "RPAREN":
                self.error(f"\\{command}() 的参数为空")
            node = self.parse_sum()
            self.expect("RPAREN")
            return node
        if tok.kind in {"NUMBER", "IDENT", "CMD", "BAR", "LBRACKET"}:
            return self.parse_atom()
        self.error(f"\\{command} 缺少参数")

    def parse_delimited_group(self, open_cmd: str, close_cmd: str) -> Node:
        # \langle ... \rangle ; tokenizer keeps them as CMD tokens.
        self.advance()  # current open CMD
        node = self.parse_sum()
        if self.peek().kind == "CMD" and self.peek().value == close_cmd:
            self.advance()
        else:
            self.error(f"缺少 \\{close_cmd}")
        return node

    # -- subscripts / raw text -----------------------------------------
    def parse_subscript(self, base: Node) -> Node:
        self.expect("OP", "_")
        raw, display = self.read_subscript_raw()
        suffix = sanitize_name_fragment(raw)
        if not isinstance(base, Variable):
            self.warnings.append("已忽略非变量上的下标")
            return base
        if not suffix:
            self.warnings.append("已忽略空下标")
            return base
        new_name = sanitize_variable_name(base.name + suffix)
        base_display = base.display or base.name
        return Variable(new_name, f"{base_display}_{{{display or suffix}}}", base.vector)

    def read_subscript_raw(self) -> tuple[str, str]:
        if self.peek().kind == "LBRACE":
            return self.read_raw_group_text("下标")
        tok = self.advance()
        if tok.kind in {"IDENT", "NUMBER"}:
            return tok.value, tok.value
        if tok.kind == "CMD":
            return tok.value, tok.value
        self.error("下标格式不正确", tok)

    def read_raw_group_text(self, context: str) -> tuple[str, str]:
        """Read a brace group as raw text.

        Returns (identifier_text, display_text).  ``identifier_text`` keeps
        only letters/digits so it can become a Node-Booster variable name.
        """
        if self.peek().kind != "LBRACE":
            # allow a single token: \mathrm d
            tok = self.advance()
            if tok.kind in {"IDENT", "NUMBER"}:
                return tok.value, tok.value
            if tok.kind == "CMD":
                return tok.value, tok.value
            self.error(f"\\{context} 需要 {{...}}", tok)

        self.advance()  # {
        depth = 1
        ident_parts: list[str] = []
        display_parts: list[str] = []
        while True:
            tok = self.peek()
            if tok.kind == "EOF":
                self.error(f"\\{context} 的花括号没有闭合", tok)
            if tok.kind == "LBRACE":
                depth += 1
                display_parts.append("{")
                self.advance()
                continue
            if tok.kind == "RBRACE":
                depth -= 1
                self.advance()
                if depth == 0:
                    break
                display_parts.append("}")
                continue
            if tok.kind in {"IDENT", "NUMBER"}:
                ident_parts.append(tok.value)
                display_parts.append(tok.value)
            elif tok.kind == "CMD":
                ident_parts.append(tok.value)
                display_parts.append(tok.value)
            elif tok.kind == "OP" and tok.value in "+-.":
                display_parts.append(tok.value)
            elif tok.kind == "COMMA":
                display_parts.append(",")
            elif tok.kind == "BAR":
                display_parts.append("|")
            else:
                # Skip structural tokens such as parentheses inside labels.
                display_parts.append(tok.value)
            self.advance()
        return "".join(ident_parts), "".join(display_parts)


# ---------------------------------------------------------------------------
# Emitting Node-Booster syntax
# ---------------------------------------------------------------------------


PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "%": 2, "**": 4}
UNARY_PRECEDENCE = 3


def _emit(node: Node, parent_prec: int = 0) -> str:
    if isinstance(node, Number):
        return node.value

    if isinstance(node, Constant):
        return node.symbol

    if isinstance(node, Variable):
        return node.name

    if isinstance(node, Unary):
        inner = _emit(node.operand, UNARY_PRECEDENCE)
        text = f"{node.op}{inner}"
        return f"({text})" if UNARY_PRECEDENCE < parent_prec else text

    if isinstance(node, Function):
        args = ",".join(_emit(arg) for arg in node.args)
        return f"{node.name}({args})"

    if isinstance(node, Vector):
        return "[" + ",".join(_emit(item) for item in node.items) + "]"

    if isinstance(node, Binary):
        prec = PRECEDENCE[node.op]
        if node.op in {"+", "-"}:
            left = _emit(node.left, prec)
            right = _emit(node.right, prec + 1)
            text = f"{left}{node.op}{right}"
        elif node.op in {"*", "/", "%"}:
            left = _emit(node.left, prec)
            right = _emit(node.right, prec + 1)
            text = f"{left}{node.op}{right}"
        elif node.op == "**":
            # Left associative power needs parentheses on its left child.
            left = _emit(node.left, prec + 1)
            right = _emit(node.right, prec)
            text = f"{left}**{right}"
        else:
            text = f"{_emit(node.left, prec)}{node.op}{_emit(node.right, prec)}"
        return f"({text})" if prec < parent_prec else text

    raise TypeError(f"Unknown AST node: {type(node).__name__}")


def emit_expression(node: Node) -> str:
    """Emit an expression accepted by Node-Booster."""

    return _emit(node, 0)


# ---------------------------------------------------------------------------
# Pretty (Unicode) renderer
# ---------------------------------------------------------------------------


def _pretty_prec(node: Node) -> int:
    if isinstance(node, Binary):
        return PRECEDENCE[node.op]
    if isinstance(node, Unary):
        return UNARY_PRECEDENCE
    return 5


def _pretty(node: Node, parent_prec: int = 0) -> str:
    if isinstance(node, Number):
        return node.value

    if isinstance(node, Constant):
        return node.symbol

    if isinstance(node, Variable):
        return node.display or node.name

    if isinstance(node, Unary):
        inner = _pretty(node.operand, UNARY_PRECEDENCE)
        text = f"{node.op}{inner}"
        return f"({text})" if UNARY_PRECEDENCE < parent_prec else text

    if isinstance(node, Function):
        if node.name == "sqrt" and len(node.args) == 1:
            text = f"√({_pretty(node.args[0])})"
        elif node.name == "abs" and len(node.args) == 1:
            text = f"|{_pretty(node.args[0])}|"
        else:
            args = ", ".join(_pretty(arg) for arg in node.args)
            text = f"{node.name}({args})"
        return text if 5 >= parent_prec else f"({text})"

    if isinstance(node, Vector):
        return "[" + ", ".join(_pretty(item) for item in node.items) + "]"

    if isinstance(node, Binary):
        prec = PRECEDENCE[node.op]
        if node.op in {"+", "-"}:
            left = _pretty(node.left, prec)
            right = _pretty(node.right, prec + 1)
            symbol = " + " if node.op == "+" else " − "
            text = f"{left}{symbol}{right}"
        elif node.op == "*":
            left = _pretty(node.left, prec)
            right = _pretty(node.right, prec + 1)
            text = _pretty_product(node.left, node.right, left, right)
        elif node.op == "/":
            left = _pretty(node.left, prec)
            right = _pretty(node.right, prec + 1)
            text = f"{left}/{right}"
        elif node.op == "%":
            text = f"{_pretty(node.left, prec)} mod {_pretty(node.right, prec + 1)}"
        elif node.op == "**":
            text = _pretty_power(node)
        else:
            text = f"{_pretty(node.left, prec)}{node.op}{_pretty(node.right, prec)}"
        return f"({text})" if prec < parent_prec else text

    return str(node)


def _pretty_product(left: Node, right: Node, left_text: str, right_text: str) -> str:
    # coefficient form: 2x, 2π, 2x²
    if isinstance(left, Number):
        if isinstance(right, (Variable, Constant)):
            return f"{left_text}{right_text}"
        if isinstance(right, Binary) and right.op == "**":
            return f"{left_text}{right_text}"
        return f"{left_text}·{right_text}"
    if isinstance(left, (Variable, Constant)) and isinstance(right, (Variable, Constant)):
        return f"{left_text}{right_text}"
    if isinstance(left, (Variable, Constant)) and isinstance(right, Binary) and right.op == "**":
        return f"{left_text}{right_text}"
    return f"{left_text}·{right_text}"


def _pretty_power(node: Binary) -> str:
    base = _pretty(node.left, PRECEDENCE["**"] + 1)
    exponent = node.right
    if isinstance(exponent, Number):
        raw = exponent.value
        if raw.startswith("-") and raw[1:].isdigit():
            digits = "".join(SUPERSCRIPT_BACK.get(c, "") for c in raw[1:])
            if digits:
                return f"{base}⁻{digits}" if len(digits) == 1 else f"{base}⁻{digits}"
        if raw.isdigit() and len(raw) == 1 and raw in SUPERSCRIPT_BACK:
            return f"{base}{SUPERSCRIPT_BACK[raw]}"
    if isinstance(exponent, Unary) and exponent.op == "-" and isinstance(exponent.operand, Number):
        raw = exponent.operand.value
        if raw.isdigit() and len(raw) == 1 and raw in SUPERSCRIPT_BACK:
            return f"{base}⁻{SUPERSCRIPT_BACK[raw]}"
    exponent_text = _pretty(exponent)
    if not isinstance(exponent, (Number, Variable, Constant, Function)):
        exponent_text = f"({exponent_text})"
    return f"{base}^{exponent_text}"


# ---------------------------------------------------------------------------
# Variable name sanitizing / collection
# ---------------------------------------------------------------------------


def sanitize_name_fragment(raw: str) -> str:
    """Sanitize a piece that will be appended to an existing variable name."""

    return re.sub(r"[^A-Za-z0-9]", "", raw or "")


def sanitize_variable_name(raw: str) -> str:
    name = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    if not name:
        return ""
    if not name[0].isalpha():
        name = "v" + name
    if name in SAFE_NAME_OVERRIDES:
        name = SAFE_NAME_OVERRIDES[name]
    if name in PY_KEYWORDS:
        name = name + "v"
    if name in RESERVED_TARGET_NAMES:
        name = name + "v"
    return name


def collect_variables(node: Node, out: Optional[dict[str, str]] = None) -> dict[str, str]:
    if out is None:
        out = {}
    if isinstance(node, Variable):
        if node.name not in out:
            out[node.name] = node.display or node.name
    elif isinstance(node, Unary):
        collect_variables(node.operand, out)
    elif isinstance(node, Binary):
        collect_variables(node.left, out)
        collect_variables(node.right, out)
    elif isinstance(node, Function):
        for arg in node.args:
            collect_variables(arg, out)
    elif isinstance(node, Vector):
        for item in node.items:
            collect_variables(item, out)
    return out


def collect_functions(node: Node, out: Optional[set[str]] = None) -> set[str]:
    if out is None:
        out = set()
    if isinstance(node, Function):
        out.add(node.name)
        for arg in node.args:
            collect_functions(arg, out)
    elif isinstance(node, Unary):
        collect_functions(node.operand, out)
    elif isinstance(node, Binary):
        collect_functions(node.left, out)
        collect_functions(node.right, out)
    elif isinstance(node, Vector):
        for item in node.items:
            collect_functions(item, out)
    return out


def collect_constants(node: Node, out: Optional[set[str]] = None) -> set[str]:
    if out is None:
        out = set()
    if isinstance(node, Constant):
        out.add(node.symbol)
    elif isinstance(node, Unary):
        collect_constants(node.operand, out)
    elif isinstance(node, Binary):
        collect_constants(node.left, out)
        collect_constants(node.right, out)
    elif isinstance(node, Function):
        for arg in node.args:
            collect_constants(arg, out)
    elif isinstance(node, Vector):
        for item in node.items:
            collect_constants(item, out)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParseResult:
    source: str
    ast: Node
    expression: str
    pretty: str
    variables: tuple[str, ...]
    variable_displays: tuple[tuple[str, str], ...]
    constants: tuple[str, ...]
    functions: tuple[str, ...]
    warnings: tuple[str, ...]

    def params_text(self) -> str:
        if not self.variable_displays:
            return ""
        return ", ".join(display for _name, display in self.variable_displays)


def parse_latex(source: str) -> ParseResult:
    """Parse one LaTeX formula and return everything the node needs."""

    text = (source or "").strip()
    if not text:
        raise LatexError("公式为空")

    parser = Parser(text)
    ast_node = parser.parse()

    variables = collect_variables(ast_node)
    # deterministic, readable order: alphabetical by Node-Booster name
    ordered = tuple(sorted(variables.items(), key=lambda kv: kv[0].lower()))
    expression = emit_expression(ast_node)
    pretty = _pretty(ast_node)

    return ParseResult(
        source=source,
        ast=ast_node,
        expression=expression,
        pretty=pretty,
        variables=tuple(name for name, _disp in ordered),
        variable_displays=ordered,
        constants=tuple(sorted(collect_constants(ast_node))),
        functions=tuple(sorted(collect_functions(ast_node))),
        warnings=tuple(parser.warnings),
    )


def parse_vector_formulas(x_source: str, y_source: str, z_source: str) -> ParseResult:
    """Parse the three rows of the Vector Expression tab."""

    labels = ("x", "y", "z")
    sources = (x_source, y_source, z_source)
    results: list[ParseResult] = []

    for label, source in zip(labels, sources):
        if not (source or "").strip():
            raise LatexError(f"{label} 行不能为空")
        try:
            results.append(parse_latex(source))
        except LatexError as exc:
            raise LatexError(f"{label} 行：{exc}") from None

    expression = "[" + ",".join(result.expression for result in results) + "]"
    pretty = "\n".join(
        f"{label} = {result.pretty}" for label, result in zip(labels, results)
    )

    variables: dict[str, str] = {}
    functions: set[str] = set()
    constants: set[str] = set()
    warnings: list[str] = []
    for result in results:
        variables.update(dict(result.variable_displays))
        functions.update(result.functions)
        constants.update(result.constants)
        warnings.extend(result.warnings)

    ordered = tuple(sorted(variables.items(), key=lambda kv: kv[0].lower()))
    return ParseResult(
        source="\n".join(sources),
        ast=results[0].ast,  # only used for metadata; expression is already a vector
        expression=expression,
        pretty=pretty,
        variables=tuple(name for name, _disp in ordered),
        variable_displays=ordered,
        constants=tuple(sorted(constants)),
        functions=tuple(sorted(functions)),
        warnings=tuple(warnings),
    )
