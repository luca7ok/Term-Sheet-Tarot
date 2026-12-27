import ast
import math
import operator
from collections.abc import Callable, Collection, Mapping
from enum import StrEnum
from pathlib import Path
from types import NoneType
from typing import Annotated, Literal, Self, get_args

import yaml
from pydantic import Field, StrictInt, model_validator

from tarot.ontology.clauses import ClauseType
from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import (
    ExtractedClause,
    LiquidationPreferenceAttributes,
    PositiveNumber,
)
from tarot.schemas.scoring import NonEmpty, RuleResult
from tarot.schemas.status import Status

Attributes = Mapping[str, object]
Condition = Callable[[Attributes], object]

_EQUALITIES: dict[type[ast.cmpop], Callable[[object, object], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
_ORDERINGS: dict[type[ast.cmpop], Callable[[float, float], bool]] = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_FLOAT_ERROR_DECIMALS = 9


def _non_null_type(annotation: object) -> type:
    [stated] = [arg for arg in get_args(annotation) if arg is not NoneType]
    unannotated: type = getattr(stated, "__origin__", stated)
    return unannotated


_ATTRIBUTE_TYPES = {
    name: _non_null_type(field.annotation)
    for name, field in LiquidationPreferenceAttributes.model_fields.items()
}


class RuleError(ValueError):
    pass


class Rule(TarotModel):
    id: NonEmpty
    when: str


class FlatRule(Rule):
    points: StrictInt


class SteppedRule(Rule):
    """Adds points for each started step of the multiple above `over`."""

    points_per_step: StrictInt
    step: PositiveNumber
    over: Annotated[float, Field(strict=True, allow_inf_nan=False)]


class RuleFile(TarotModel):
    clause_type: Literal[ClauseType.liquidation_preference]
    version: NonEmpty
    benchmark: LiquidationPreferenceAttributes
    rules: tuple[FlatRule | SteppedRule, ...]

    @property
    def base_rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.id for rule in self.rules if rule.when == "true")

    @model_validator(mode="after")
    def _rules_are_usable(self) -> Self:
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("rule ids must not repeat")
        if not self.base_rule_ids:
            raise ValueError("one rule must have the condition 'true'")
        for rule in self.rules:
            _parse_condition(rule, _ATTRIBUTE_TYPES)
            _check_types(rule, _ATTRIBUTE_TYPES)
        return self


def load_rules(path: Path) -> RuleFile:
    return RuleFile.model_validate(yaml.safe_load(path.read_bytes()))


def _compile(node: ast.expr, names: Collection[str]) -> Condition:
    match node:
        case ast.Constant(value=None | bool() | int() | float() | str() as value):
            return lambda attrs: value
        case ast.Name(id="true" | "false" as name):
            return lambda attrs: name == "true"
        case ast.Name(id=name) if name in names:
            return lambda attrs: attrs[name]
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            negated = _compile(operand, names)
            return lambda attrs: not _boolean(negated(attrs))
        case ast.BoolOp(op=op, values=values):
            parts = [_compile(value, names) for value in values]
            combine = all if isinstance(op, ast.And) else any
            return lambda attrs: combine(_boolean(part(attrs)) for part in parts)
        case ast.Compare(
            left=left, ops=[ast.Is() | ast.IsNot() as op], comparators=[ast.Constant(value=None)]
        ):
            tested = _compile(left, names)
            is_null = isinstance(op, ast.Is)
            return lambda attrs: (tested(attrs) is None) == is_null
        case ast.Compare(left=left, ops=[op], comparators=[right]) if type(op) in _EQUALITIES:
            equality = _EQUALITIES[type(op)]
            a, b = _compile(left, names), _compile(right, names)
            return lambda attrs: equality(a(attrs), b(attrs))
        case ast.Compare(left=left, ops=[op], comparators=[right]) if type(op) in _ORDERINGS:
            ordering = _ORDERINGS[type(op)]
            low, high = _compile(left, names), _compile(right, names)
            return lambda attrs: ordering(_number(low(attrs)), _number(high(attrs)))
    raise RuleError(f"{ast.unparse(node)!r} is not allowed in a condition")


def _type_of(node: ast.expr, types: Mapping[str, type]) -> type:
    match node:
        case ast.Constant(value=value):
            return float if type(value) is int else type(value)
        case ast.Name(id="true" | "false"):
            return bool
        case ast.Name(id=name):
            return types[name]
        case ast.UnaryOp(operand=operand):
            _require_boolean(operand, types)
            return bool
        case ast.BoolOp(values=operands):
            for part in operands:
                _require_boolean(part, types)
            return bool
        case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot()]):
            _type_of(left, types)
            return bool
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            a, b = _type_of(left, types), _type_of(right, types)
            if type(op) in _ORDERINGS:
                comparable = a is b is float
            else:
                comparable = (
                    (a is b and a is not NoneType) or _is_member(left, b) or _is_member(right, a)
                )
            if comparable:
                return bool
    raise RuleError(f"cannot compare {ast.unparse(node)}")


def _is_member(node: ast.expr, enum: type) -> bool:
    return isinstance(node, ast.Constant) and issubclass(enum, StrEnum) and node.value in enum


def _require_boolean(node: ast.expr, types: Mapping[str, type]) -> None:
    if _type_of(node, types) is not bool:
        raise RuleError(f"{ast.unparse(node)} is not true or false")


def _check_types(rule: Rule, types: Mapping[str, type]) -> None:
    try:
        _require_boolean(ast.parse(rule.when, mode="eval").body, types)
    except RuleError as error:
        raise RuleError(f"rule {rule.id}: {error}") from error


def _boolean(value: object) -> bool:
    if isinstance(value, bool):
        return value
    raise RuleError(f"expected true or false, got {value!r}")


def _number(value: object) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    raise RuleError(f"cannot order {value!r}, expected a number")


def _parse_condition(rule: Rule, names: Collection[str]) -> Condition:
    try:
        return _compile(ast.parse(rule.when, mode="eval").body, names)
    except SyntaxError as error:
        raise RuleError(f"rule {rule.id}: condition does not parse: {error}") from error
    except RuleError as error:
        raise RuleError(f"rule {rule.id}: {error}") from error


def eval_condition(rule: Rule, attrs: Attributes) -> bool:
    condition = _parse_condition(rule, attrs.keys())
    try:
        return _boolean(condition(attrs))
    except RuleError as error:
        raise RuleError(f"rule {rule.id}: {error}") from error


def score_clause(clause: ExtractedClause, rules: RuleFile) -> RuleResult:
    if clause.status is not Status.ok:
        raise RuleError(f"cannot score a clause with status {clause.status.value!r}")
    multiple = clause.attributes.multiple
    if multiple is None:
        raise RuleError("cannot score a clause with null multiple")
    if clause.attributes.participating is None:
        raise RuleError("cannot score a clause with null participating")
    attrs = clause.attributes.model_dump()
    fired = tuple(
        (rule.id, _points(rule, multiple)) for rule in rules.rules if eval_condition(rule, attrs)
    )
    benchmark = rules.benchmark.model_dump(exclude_none=True)
    return RuleResult(
        score=max(0, min(100, sum(points for _, points in fired))),
        fired=fired,
        base_rule_ids=rules.base_rule_ids,
        deviations=tuple(name for name, value in benchmark.items() if attrs[name] != value),
        worse_than_benchmark=any(
            points > 0 for rule_id, points in fired if rule_id not in rules.base_rule_ids
        ),
        rules_version=rules.version,
    )


def _points(rule: FlatRule | SteppedRule, multiple: float) -> int:
    if isinstance(rule, FlatRule):
        return rule.points
    # shortcut: steps always count the multiple, add an attribute key when another clause needs one
    steps = round((multiple - rule.over) / rule.step, _FLOAT_ERROR_DECIMALS)
    if math.isinf(steps):
        raise RuleError(f"rule {rule.id}: multiple {multiple} is too large to score")
    return rule.points_per_step * max(0, math.ceil(steps))
