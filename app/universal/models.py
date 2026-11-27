"""Typed Pydantic v2 models for the Universal Business Mix / Resource Constructor."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DecisionVariable(BaseModel):
    """Any quantitative or binary business decision variable."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=140)
    var_type: Literal["continuous", "integer", "binary"] = "continuous"
    lower_bound: float = Field(default=0.0)
    upper_bound: float = Field(default=1e9)
    obj_coeff: float = Field(default=0.0)
    quad_coeff: float = Field(default=0.0)

    @model_validator(mode="after")
    def _check_bounds(self) -> DecisionVariable:
        if self.var_type == "binary":
            self.lower_bound = 0.0
            self.upper_bound = 1.0
        if self.upper_bound < self.lower_bound:
            raise ValueError(f"Variable '{self.id}': upper_bound < lower_bound")
        return self


class BusinessConstraint(BaseModel):
    """Linear business rule / resource limit / regulatory ratio."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=140)
    operator: Literal["<=", ">=", "=="] = "<="
    rhs: float
    coefficients: dict[str, float] = Field(default_factory=dict)


class UniversalModel(BaseModel):
    """Complete arbitrary business / banking / logistics optimization problem."""

    id: str | None = None
    name: str = Field(default="Универсальная бизнес-модель", min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    sense: Literal["maximize", "minimize"] = "maximize"
    variables: list[DecisionVariable] = Field(..., min_length=1)
    constraints: list[BusinessConstraint] = Field(default_factory=list)


class UniversalVariableResult(BaseModel):
    """Optimal decision variable value and contribution."""

    id: str
    name: str
    var_type: str
    value: float
    lower_bound: float
    upper_bound: float
    obj_coeff: float
    contribution: float
    bound_status: Literal["AT_LOWER", "AT_UPPER", "INTERIOR"]


class UniversalConstraintResult(BaseModel):
    """Constraint utilization, slack, and dual shadow price (marginal value)."""

    id: str
    name: str
    lhs: float
    operator: str
    rhs: float
    slack: float
    utilization_pct: float
    is_binding: bool
    shadow_price: float | None = None


class UniversalSolveResult(BaseModel):
    """Full mathematical & business insight output from the Universal Solver."""

    model_name: str
    status: Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "ERROR"]
    solver_engine: str
    sense: str
    objective_value: float
    runtime_sec: float
    variables: list[UniversalVariableResult]
    constraints: list[UniversalConstraintResult]
    bottleneck_insights: list[str]
