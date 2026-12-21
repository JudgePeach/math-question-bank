"""Explicit exclusions must inspect the whole visible problem before SQL LIMIT."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from mathbank.database import Base, Question
from mathbank.paper_prerequisites import (
    apply_prerequisite_exclusions, excluded_prerequisite, recognized_prerequisites,
)


@pytest.mark.parametrize(("prompt", "result"), [
    ("判断函数奇偶性。尚未学指数函数、对数函数和三角函数。", ["指数函数", "对数函数", "三角函数"]),
    ("只考指数函数的单调性，已经学过对数，不使用三角函数", ["三角函数"]),
    ("未学指数、对数；另考三角函数", ["指数函数", "对数函数"]),
    ("三角函数尚未学过。可以用对数。", ["三角函数"]),
    ("不要用对数函数或三角函数，指数函数可以用", ["对数函数", "三角函数"]),
    ("排除指数函数，不排除三角函数", ["指数函数"]),
    ("不要排除对数函数，并非尚未学过三角函数", []),
    ("学完三角函数后考正弦函数，指数函数作为例题", []),
    ("未学导数；使用指数函数", []),
    ("不用正弦定理，仍可使用余弦和正切", []),
    ("不要考三角函数的周期性，允许用三角函数判断奇偶", []),
])
def test_only_explicit_negative_lists(prompt, result):
    assert recognized_prerequisites(prompt) == result


@pytest.mark.parametrize("notation", [
    r"y=\eu^x", r"y=\upe^{1-x}", r"e^{x+1}", r"\mathrm{e}^{-x}", r"2^{\frac{x}{3}}",
    r"\left(\dfrac{1}{2}\right)^{-x}", r"(0.25)^{t}", r"(3/2)^x", r"{\tfrac{2}{3}}^{x}",
    r"x\eu^x", r"\left(\frac12\right)^x", r"2(0.5)^x", r"\sqrt{2}^{t}", r"e^\theta", "2^(x+1)", r"\exp(-x)", "指数函数的图象",
])
def test_constant_base_and_variable_exponent(notation):
    assert excluded_prerequisite(notation, 1)


@pytest.mark.parametrize("notation", [
    r"4^{\frac{3}{2}}", r"x^{2}", r"x^{3}", r"1^{x}", r"(1/1)^x", r"(\frac11)^x", r"f(2)^x", r"(0)^x", r"(-2)^x",
    r"\frac{x}{2}^{x}", r"x_{2}^{x}", r"2^{\pi+\sqrt{3}}", r"2^{π}", r"\eu^2", r"x^{x}",
    r"\log_{2}{x}", "有 2 对数据满足条件，求数对数目。",
])
def test_powers_need_variable_exponent_and_confirmed_positive_nonunit_constant(notation):
    assert not excluded_prerequisite(notation, 1)


@pytest.mark.parametrize(("text", "mask", "hit"), [
    (r"\begin{choices}\item x^2\item \ln x\end{choices}", 2, True),
    (r"\mathrm{log}_{2}x", 2, True), ("lg(x)+log_2 x", 2, True), ("对数据作图。", 2, False),
    (r"\operatorname{sin} x", 4, True), ("y=cosx", 4, True), (r"\arctan x", 4, True), (r"x\sin x", 4, True),
    ("cosmetic variable, catalog, exponential data", 7, False),
    (r"`\ln x`；\verb|\sin x|", 7, False), (r"<!-- 数学 \ln x --> y=x^2", 7, False),
    (r"![示例](/static/uploads/log_2_x.png)；\includegraphics{2^x.png}", 7, False),
    (r"\url{2^x} 及 \href{/static/uploads/ln(x).png}{图一}", 7, False),
    (r"\begin{tikzpicture}\node {$\sin x$};\end{tikzpicture}", 7, False),
    (r"<code>三角函数</code>；y=x^2；/static/uploads/2^x.png", 7, False),
    (r"\texttt{\eu^x}；\begin{choices}\item \cos x\end{choices}", 4, True),
])
def test_family_separation_choices_and_literal_material(text, mask, hit):
    assert bool(excluded_prerequisite(text, mask)) == hit


def test_sql_limits_only_after_visible_stems_are_checked():
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add_all([Question(content=r"旧题，判断 $x^3$ 的奇偶性。", answer_markdown=r"可推广到 \sin x。"),
                        Question(content=r"新题，判断 $\ln x$ 的奇偶性。"),
                        Question(content=r"新题，选项 D 为 $\sin x$。")])
            db.commit()
            newest = db.query(Question).order_by(Question.id.desc())
            limited = apply_prerequisite_exclusions(newest, "尚未学对数和三角函数").limit(1).one()
            assert limited.id == 1
            assert apply_prerequisite_exclusions(newest, "复习三角函数") is newest
    finally:
        engine.dispose()
