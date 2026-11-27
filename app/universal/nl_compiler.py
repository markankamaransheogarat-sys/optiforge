"""Autonomous Russian/English Natural-Language-to-MILP Mathematical Compiler (Zero LLM Required)."""

from __future__ import annotations

import re

from app.universal.models import (
    BusinessConstraint,
    DecisionVariable,
    DomainCategory,
    UniversalModel,
)

_SENSE_MIN_RE = re.compile(r"(минимиз|затрат|издерж|расход|стоимост|штраф|minimize|cost)", re.I)
_SENSE_MAX_RE = re.compile(
    r"(максимиз|прибыл|марж|доход|выруч|ebitda|profit|margin|maximize)", re.I
)

# Formal algebraic constraint e.g. "2*X + 3*Y <= 120" or "2 A + 3 B >= 40"
_EQ_LINE_RE = re.compile(r"([a-zA-Zа-яА-ЯёЁ0-9_.\s+\-*]+?)\s*(<=|>=|==|=)\s*(-?\d+(?:[.,]\d+)?)")
_TERM_RE = re.compile(
    r"([+-]?)\s*(?:(\d+(?:[.,]\d+)?)\s*\*?\s*)?([a-zA-Zа-яА-ЯёЁ_][a-zA-Zа-яА-ЯёЁ0-9_]*)"
)


def _slug_var(name: str, idx: int) -> str:
    latin = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip()).strip("_").upper()
    if latin and latin[0].isalpha():
        return latin[:24]
    return f"VAR_{idx + 1}"


def _parse_float(raw: str) -> float:
    return float(raw.replace(",", "."))


def compile_natural_language_model(
    prompt: str,
    domain_category: DomainCategory = "general",
) -> UniversalModel | None:
    """Compile explicit custom items, bounds, and equations into a fresh UniversalModel.

    Returns None when the prompt lacks custom mathematical structure so callers can
    fall back to industry template instantiation.
    """
    text = re.sub(
        r"^(?:модел\w*[^:]{0,25}|план[^:]{0,20}|задач\w*[^:]{0,20}|построй[^:]{0,30}):\s*",
        "",
        prompt.strip(),
        flags=re.I,
    )
    if len(text) < 8:
        return None

    sense = (
        "minimize"
        if (_SENSE_MIN_RE.search(text) and not _SENSE_MAX_RE.search(text))
        else "maximize"
    )

    # Split clauses by newline or semicolon (preserving commas inside item clauses where appropriate)
    raw_clauses = [c.strip() for c in re.split(r"[\n;]+", text) if c.strip()]
    # If single line with commas and no semicolons, inspect sub-clauses too
    if len(raw_clauses) == 1 and "," in text:
        # Only split on commas if not inside a single equation constraint with ":"
        raw_clauses = [c.strip() for c in text.split(",") if c.strip()]

    variables: list[DecisionVariable] = []
    var_by_alias: dict[str, str] = {}
    constraints: list[BusinessConstraint] = []

    def _register_var(
        label: str,
        obj_coef: float,
        lb: float = 0.0,
        ub: float = 1e6,
        var_type: str = "continuous",
    ) -> DecisionVariable:
        key_lower = label.strip().lower()
        if key_lower in var_by_alias:
            existing_id = var_by_alias[key_lower]
            for v in variables:
                if v.id == existing_id:
                    return v
        vid = _slug_var(label, len(variables))
        # Ensure unique ID
        used = {v.id for v in variables}
        if vid in used:
            vid = f"V_{len(variables) + 1}_{vid[:12]}"
        dv = DecisionVariable(
            id=vid,
            name=label.strip()[:120],
            var_type=var_type,  # type: ignore[arg-type]
            unit="ед.",
            lower_bound=lb,
            upper_bound=ub,
            obj_coeff=obj_coef,
        )
        variables.append(dv)
        var_by_alias[key_lower] = vid
        var_by_alias[vid.lower()] = vid
        return dv

    # Pass 1: Extract named variables & items from clauses containing objective specs
    # Patterns:
    # - "Товар А прибыль 500" / "Продукт X: маржа 300, от 5 до 50" / "Сыр доход 85"
    # - "X = 500" / "Цена Х 500"
    item_pat = re.compile(
        r"^(?P<label>[A-Za-zА-Яа-яЁё0-9 _\-]{2,45}?)"
        r"(?:\s*[:=\-]\s*|\s+(?:прибыл\w*|марж\w*|доход\w*|стоимост\w*|затрат\w*|цена|profit|cost|obj)\s+)"
        r"(?P<coef>-?\d+(?:[.,]\d+)?)",
        re.I,
    )
    cap_header_pat = re.compile(
        r"(?:бюджет|станок|линия|мощност\w*|лимит|ресурс|склад|ограничен\w*|спрос|норма|квота|kap|cap|budget)",
        re.I,
    )

    constraint_clauses: list[str] = []

    for clause in raw_clauses:
        # Check if clause explicitly encodes a resource/constraint equation (contains <=, >=, ==, or cap word + colon)
        if any(op in clause for op in ("<=", ">=", "==")) or (
            ":" in clause and cap_header_pat.search(clause.split(":", 1)[0])
        ):
            constraint_clauses.append(clause)
            continue

        # Otherwise try matching item variable specification
        # Also detect standalone bounds inside same clause: "(от 10 до 50)" / "мин 10" / "макс 80" / "цел" / "бинар"
        m_item = item_pat.match(clause)
        if m_item and not cap_header_pat.match(m_item.group("label")):
            label = m_item.group("label").strip()
            coef = _parse_float(m_item.group("coef"))
            lb, ub = 0.0, 1e6
            vtype = "continuous"
            if re.search(r"(бинар|да/нет|0/1|binary)", clause, re.I):
                vtype = "binary"
                ub = 1.0
            elif re.search(r"(цел|шт\b|вагон|рейс|integer)", clause, re.I):
                vtype = "integer"

            m_min = re.search(r"(?:мин\w*|не менее|от)\s+(\d+(?:[.,]\d+)?)", clause, re.I)
            m_max = re.search(r"(?:макс\w*|не более|до)\s+(\d+(?:[.,]\d+)?)", clause, re.I)
            if m_min:
                lb = _parse_float(m_min.group(1))
            if m_max:
                ub = max(lb, _parse_float(m_max.group(1)))

            _register_var(label, coef, lb=lb, ub=ub, var_type=vtype)
            continue

        # Catch "не более X" / "минимум X" constraint clauses
        if cap_header_pat.search(clause):
            constraint_clauses.append(clause)

    # Pass 2: Extract constraints from constraint_clauses (or algebraic equations anywhere in text)
    def _match_var_alias(raw_name: str) -> str | None:
        cleaned = raw_name.strip().lower()
        if cleaned in var_by_alias:
            return var_by_alias[cleaned]
        for alias, vid in var_by_alias.items():
            if alias in cleaned or cleaned in alias:
                return vid
        return None

    for c_idx, clause in enumerate(constraint_clauses):
        # Format A: "Станок максимум 120 часов: Товар А 2, Товар Б 3" or "Станок <= 120: Товар А тратит 2 ..."
        if ":" in clause:
            head, body = clause.split(":", 1)
            rhs_m = re.search(
                r"(<=|>=|==|макс\w*|не более|мин\w*|не менее|лимит)\D{0,10}(-?\d+(?:[.,]\d+)?)",
                head,
                re.I,
            )
            if not rhs_m:
                rhs_m = re.search(r"(-?\d+(?:[.,]\d+)?)", head)
            if rhs_m:
                rhs_val = _parse_float(rhs_m.group(rhs_m.lastindex or 1))
                op: str = "<="
                if ">=" in head or re.search(r"(мин\w*|не менее|>=)", head, re.I):
                    op = ">="
                elif "==" in head or re.search(r"(ровно|точно|==)", head, re.I):
                    op = "=="

                coefs: dict[str, float] = {}
                for alias, vid in var_by_alias.items():
                    # Look for alias followed by numeric weight (e.g. "Товар А тратит 2" or "Товар А 2")
                    pat = re.compile(rf"{re.escape(alias)}\D{{0,15}}(-?\d+(?:[.,]\d+)?)", re.I)
                    pm = pat.search(body)
                    if pm:
                        coefs[vid] = _parse_float(pm.group(1))
                if not coefs and variables:
                    # Equal sum constraint across all declared variables
                    coefs = {v.id: 1.0 for v in variables}

                if coefs:
                    constraints.append(
                        BusinessConstraint(
                            id=f"NL_CON_{c_idx + 1}",
                            name=head.strip()[:120],
                            operator=op,  # type: ignore[arg-type]
                            rhs=rhs_val,
                            coefficients=coefs,
                        )
                    )
                    continue

        # Format B: Algebraic line e.g. "2*X + 3*Y <= 120" or "Товар А + Товар Б <= 50"
        m_eq = _EQ_LINE_RE.search(clause)
        if m_eq:
            lhs_expr, raw_op, rhs_s = m_eq.groups()
            op_clean = "==" if raw_op == "=" else raw_op
            rhs_val = _parse_float(rhs_s)
            coefs = {}

            # First match known variable names (which may contain spaces!) in lhs_expr
            remaining_expr = lhs_expr
            for alias, vid in sorted(var_by_alias.items(), key=lambda kv: len(kv[0]), reverse=True):
                pat = re.compile(
                    rf"(?P<sgn>[+-]?)\s*(?:(?P<num>\d+(?:[.,]\d+)?)\s*\*?\s*)?{re.escape(alias)}(?=\s|[+-]|$)",
                    re.I,
                )
                for pm in pat.finditer(remaining_expr):
                    sgn = -1.0 if pm.group("sgn") == "-" else 1.0
                    num = _parse_float(pm.group("num")) if pm.group("num") else 1.0
                    coefs[vid] = coefs.get(vid, 0.0) + sgn * num
                remaining_expr = pat.sub(" ", remaining_expr)

            # Match single-token algebraic variables (X, Y, A, B) if not yet registered
            for tm in _TERM_RE.finditer(lhs_expr):
                sgn_s, num_s, tok = tm.groups()
                vid = _match_var_alias(tok)
                if vid is None and len(tok) <= 8 and not cap_header_pat.search(tok):
                    vid = _register_var(tok, obj_coef=1.0).id
                if vid and vid not in coefs:
                    sgn = -1.0 if sgn_s == "-" else 1.0
                    num = _parse_float(num_s) if num_s else 1.0
                    coefs[vid] = sgn * num

            if coefs:
                constraints.append(
                    BusinessConstraint(
                        id=f"NL_CON_{c_idx + 1}",
                        name=clause.strip()[:120],
                        operator=op_clean,  # type: ignore[arg-type]
                        rhs=rhs_val,
                        coefficients=coefs,
                    )
                )
                continue

        # Format C: Simple aggregate cap ("Бюджет не более 1000" / "Лимит 500")
        m_num = re.search(r"(-?\d+(?:[.,]\d+)?)", clause)
        if m_num and variables:
            rhs_val = _parse_float(m_num.group(1))
            op = ">=" if re.search(r"(мин\w*|не менее|>=)", clause, re.I) else "<="
            constraints.append(
                BusinessConstraint(
                    id=f"NL_CON_{c_idx + 1}",
                    name=clause.strip()[:120],
                    operator=op,  # type: ignore[arg-type]
                    rhs=rhs_val,
                    coefficients={v.id: 1.0 for v in variables},
                )
            )

    if len(variables) >= 2 and (constraints or any(v.obj_coeff != 0.0 for v in variables)):
        return UniversalModel(
            id=None,
            domain_category=domain_category,
            version_tag="NLP-Сборка",
            name="Авто-модель по бизнес-правилам (NLP → MILP)",
            description=f"Синтезировано из текста без внешнего LLM: «{prompt[:180]}»",
            sense=sense,  # type: ignore[arg-type]
            variables=variables,
            constraints=constraints,
        )

    return None
