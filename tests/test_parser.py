# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for the bpy-free LaTeX parser.  Run with plain Python."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from latex_parser import LatexError, parse_latex, parse_vector_formulas  # noqa: E402


class TestParser(unittest.TestCase):
    def test_required_example(self):
        result = parse_latex(r"A\sin(kt-\frac{2\pi x}{\lambda})")
        self.assertEqual(result.expression, "A*sin(k*t-2*π*x/lam)")
        self.assertEqual(result.variables, ("A", "k", "lam", "t", "x"))
        self.assertEqual(result.constants, ("π",))
        self.assertEqual(result.functions, ("sin",))
        self.assertIn("λ", result.pretty)
        self.assertNotIn("lam", result.pretty)

    def test_fraction_and_parentheses(self):
        result = parse_latex(r"\frac{a+b}{c-d}")
        self.assertEqual(result.expression, "(a+b)/(c-d)")
        self.assertEqual(result.pretty, "(a + b)/(c − d)")

    def test_sqrt(self):
        self.assertEqual(parse_latex(r"\sqrt{x}").expression, "sqrt(x)")
        self.assertEqual(parse_latex(r"\sqrt[3]{x}").expression, "x**(1/3)")
        self.assertEqual(parse_latex(r"\sqrt{x^2+y^2}").expression, "sqrt(x**2+y**2)")

    def test_powers(self):
        self.assertEqual(parse_latex(r"\sin^2 x + \cos^2 x").expression, "sin(x)**2+cos(x)**2")
        self.assertEqual(parse_latex("2ab^2").expression, "2*a*b**2")
        self.assertEqual(parse_latex(r"(a+b)^2").expression, "(a+b)**2")

    def test_implicit_multiplication(self):
        self.assertEqual(parse_latex("2(x+1)").expression, "2*(x+1)")
        self.assertEqual(parse_latex("(a+b)(c-d)").expression, "(a+b)*(c-d)")
        self.assertEqual(parse_latex(r"2\pi r").expression, "2*π*r")
        self.assertEqual(parse_latex(r"\frac{1}{2}x").expression, "1/2*x")

    def test_functions(self):
        self.assertEqual(parse_latex(r"\cot(x)").expression, "1/tan(x)")
        self.assertEqual(parse_latex(r"\sec(x)").expression, "1/cos(x)")
        self.assertEqual(parse_latex(r"\csc(x)").expression, "1/sin(x)")
        self.assertEqual(parse_latex(r"\ln x").expression, "log(x)")
        self.assertEqual(parse_latex(r"\log_{10}(x)").expression, "log(x,10)")
        self.assertEqual(parse_latex(r"\operatorname{clamp}(x,0,1)").expression, "clamp(x,0,1)")

    def test_absolute_value(self):
        self.assertEqual(parse_latex("|x-1|").expression, "abs(x-1)")
        self.assertEqual(parse_latex("2|x|").expression, "2*abs(x)")
        self.assertEqual(parse_latex(r"\abs{x}").expression, "abs(x)")

    def test_function_without_parentheses(self):
        self.assertEqual(parse_latex(r"\sin 2x").expression, "sin(2*x)")
        self.assertEqual(parse_latex(r"\sin x\cos x").expression, "sin(x)*cos(x)")
        self.assertEqual(parse_latex(r"\frac12").expression, "1/2")
        self.assertEqual(parse_latex(r"x^2y").expression, "x**2*y")

    def test_greek_mapping(self):
        result = parse_latex(r"\alpha\beta+\lambda")
        self.assertEqual(result.expression, "alpha*beta+lam")
        self.assertEqual(result.variables, ("alpha", "beta", "lam"))

    def test_subscripts(self):
        self.assertEqual(parse_latex(r"x_{max}+y_{1}").expression, "xmax+y1")
        self.assertEqual(parse_latex(r"x_{i+1}").expression, "xi1")

    def test_multi_letter_via_mathrm(self):
        self.assertEqual(parse_latex(r"\mathrm{velocity}\cdot t").expression, "velocity*t")
        self.assertEqual(parse_latex(r"\text{speed}").expression, "speed")
        # latex/parameter are our own input socket names; avoid collisions
        self.assertEqual(parse_latex(r"\mathrm{latex}").expression, "latexv")
        self.assertEqual(parse_latex(r"\mathrm{parameter}").expression, "parameterv")

    def test_modulo_and_operators(self):
        self.assertEqual(parse_latex(r"a\%b").expression, "a%b")
        self.assertEqual(parse_latex(r"3.5 \cdot x \div 2").expression, "3.5*x/2")

    def test_vector_literal(self):
        result = parse_latex("[x, y, z]")
        self.assertEqual(result.expression, "[x,y,z]")
        self.assertEqual(result.variables, ("x", "y", "z"))

    def test_vector_formulas(self):
        result = parse_vector_formulas(r"A\sin(kt)", "0", r"\frac{x}{L}")
        self.assertEqual(result.expression, "[A*sin(k*t),0,x/L]")
        self.assertEqual(result.variables, ("A", "k", "L", "t", "x"))
        self.assertIn("x =", result.pretty)

    def test_empty_vector_row(self):
        with self.assertRaises(LatexError):
            parse_vector_formulas("x", "", "z")

    def test_errors(self):
        for source in (
            r"\int_0^1 x dx",
            r"\sum x",
            r"\pm x",
            "a=b",
            r"\foo(x)",
            r"\frac{a}",
            r"\sin()",
        ):
            with self.subTest(source=source):
                with self.assertRaises(LatexError):
                    parse_latex(source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
