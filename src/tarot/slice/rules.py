import ast
import math
import operator
from collections.abc import Callable, Collection, Mapping
from enum import StrEnum
from functools import cache
from pathlib import Path
from types import NoneType
from typing import Annotated, Any, Self, get_args, get_origin

import yaml
from pydantic import Field, StrictInt, ValidationInfo, field_validator, model_validator

from tarot.ontology.clauses import BENCHMARK, ClauseType
from tarot.schemas.base import TarotModel
from tarot.schemas.extraction import (
    ATTRIBUTES,
    BoardCompositionAttributes,
    ClauseAttributes,
    ExtractedClause,
    ExtractedType,
    PositiveNumber,
    attributes_of,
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
RULES_DIR = Path(__file__).parents[3] / "rules"


def _non_null_type(annotation: object) -> Any:
    [stated] = [arg for arg in get_args(annotation) if arg is not NoneType]
    unannotated = stated.__origin__ if get_origin(stated) is Annotated else stated
    return float if unannotated is int else unannotated


_DERIVED_TYPES: dict[ClauseType, dict[str, type]] = {
    ClauseType.board_composition: {"investor_majority": bool},
}
ATTRIBUTE_TYPES: dict[ClauseType, dict[str, type]] = {
    clause_type: {
        **{name: _non_null_type(field.annotation) for name, field in model.model_fields.items()},
        **_DERIVED_TYPES.get(clause_type, {}),
    }
    for clause_type, model in ATTRIBUTES.items()
}
REQUIRED: dict[ClauseType, tuple[str, ...]] = {
    clause_type: tuple(
        name
        for name, field in type(BENCHMARK[clause_type]).model_fields.items()
        if field.is_required()
    )
    for clause_type in ATTRIBUTES
}


def derived_values(attributes: ClauseAttributes) -> dict[str, object]:
    if isinstance(attributes, BoardCompositionAttributes):
        return {"investor_majority": attributes.investor_majority}
    return {}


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
    clause_type: ExtractedType
    version: NonEmpty
    benchmark: ClauseAttributes
    rules: tuple[FlatRule | SteppedRule, ...]

    @field_validator("benchmark", mode="before")
    @classmethod
    def _benchmark_of_the_clause_type(cls, value: object, info: ValidationInfo) -> object:
        if "clause_type" not in info.data:
            return value
        return attributes_of(info.data["clause_type"], value)

    @property
    def base_rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.id for rule in self.rules if rule.when == "true")

    @model_validator(mode="after")
    def _benchmark_is_the_ontology_benchmark(self) -> Self:
        ontology = BENCHMARK[self.clause_type]
        for name, value in self.benchmark.model_dump(exclude_none=True).items():
            if getattr(ontology, name, value) != value:
                raise ValueError(f"benchmark {name} must be {getattr(ontology, name)!r}")
        return self

    @model_validator(mode="after")
    def _rules_are_usable(self) -> Self:
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("rule ids must not repeat")
        if not self.base_rule_ids:
            raise ValueError("one rule must have the condition 'true'")
        stepped = any(isinstance(rule, SteppedRule) for rule in self.rules)
        if stepped and self.clause_type is not ClauseType.liquidation_preference:
            raise ValueError("a stepped rule counts the multiple, which only a preference has")
        types = ATTRIBUTE_TYPES[self.clause_type]
        for rule in self.rules:
            _parse_condition(rule, types)
            _check_types(rule, types)
        return self


def load_rules(path: Path) -> RuleFile:
    return RuleFile.model_validate(yaml.safe_load(path.read_bytes()))


@cache
def rules_for(clause_type: ClauseType) -> RuleFile:
    rules = load_rules(RULES_DIR / f"{clause_type.value}.yaml")
    if rules.clause_type is not clause_type:
        raise RuleError(f"{clause_type.value}.yaml holds {rules.clause_type} rules")
    return rules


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
        case ast.Compare(
            left=ast.Constant(value=str() as member),
            ops=[ast.In() | ast.NotIn() as op],
            comparators=[ast.Name(id=name)],
        ) if name in names:
            wanted = isinstance(op, ast.In)
            return lambda attrs: (member in _set(attrs[name], node)) == wanted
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
        case ast.Compare(left=left, ops=[ast.In() | ast.NotIn()], comparators=[right]):
            holder = _type_of(right, types)
            if get_origin(holder) is not frozenset:
                raise RuleError(f"{ast.unparse(node)!r} is not allowed in a condition")
            if _is_member(left, get_args(holder)[0]):
                return bool
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            a, b = _type_of(left, types), _type_of(right, types)
            if type(op) in _ORDERINGS:
                comparable = a is b is float
            else:
                comparable = (
                    (a is b and isinstance(a, type) and a is not NoneType)
                    or _is_member(left, b)
                    or _is_member(right, a)
                )
            if comparable:
                return bool
    raise RuleError(f"cannot compare {ast.unparse(node)}")


def _is_member(node: ast.expr, enum: type) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(enum, type)
        and issubclass(enum, StrEnum)
        and node.value in enum
    )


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


def _set(value: object, node: ast.expr) -> frozenset[object]:
    if isinstance(value, frozenset):
        return value
    if value is None:
        raise RuleError(f"{ast.unparse(node)!r} looks inside a null value")
    raise RuleError(f"{ast.unparse(node)!r} is not allowed in a condition")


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
    if clause.clause_type is not rules.clause_type:
        raise RuleError(f"{rules.clause_type} rules cannot score the {clause.clause_type} clause")
    if clause.status is not Status.ok:
        raise RuleError(f"cannot score a clause with status {clause.status.value!r}")
    attrs = clause.attributes.model_dump()
    for name in REQUIRED[clause.clause_type]:
        if attrs[name] is None:
            raise RuleError(f"cannot score a clause with null {name}")
    attrs |= derived_values(clause.attributes)
    fired = tuple(
        (rule.id, _points(rule, clause)) for rule in rules.rules if eval_condition(rule, attrs)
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


def _points(rule: FlatRule | SteppedRule, clause: ExtractedClause) -> int:
    if isinstance(rule, FlatRule):
        return rule.points
    multiple = clause.liquidation_terms().multiple
    if multiple is None:
        raise RuleError("cannot score a clause with null multiple")
    # shortcut: steps always count the multiple, add an attribute key when another clause needs one
    steps = round((multiple - rule.over) / rule.step, _FLOAT_ERROR_DECIMALS)
    if math.isinf(steps):
        raise RuleError(f"rule {rule.id}: multiple {multiple} is too large to score")
    return rule.points_per_step * max(0, math.ceil(steps))
