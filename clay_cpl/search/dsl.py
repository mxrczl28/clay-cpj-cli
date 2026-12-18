"""Translate CPJ filter objects into Clay's upgraded search language.

Field reference: clay searches query-mode reference. Only generate known
predicates. A legacy filter with no equivalent must never widen a search.
"""
import json

from ..enums import SIZE_CODE_TO_LABEL
from ..exceptions import ClayAPIError
from .signals import norm_domain, norm_linkedin


def values(items):
    if not isinstance(items, list) or not items or not all(isinstance(s, str) and s.strip() for s in items):
        raise ClayAPIError("Expected a nonempty list of search strings")
    return "(" + ", ".join(json.dumps(s, ensure_ascii=False) for s in items) + ")"


def number(n, minimum=0):
    if type(n) is not int or n < minimum:
        raise ClayAPIError(f"Expected an integer >= {minimum}, got {n!r}")
    return n


def add_fields(params, clauses, names, operator="in"):
    for key, field in names.items():
        if key in params:
            items = params.pop(key)
            if field.endswith("company_size") and isinstance(items, list):
                items = [SIZE_CODE_TO_LABEL.get(x, x) for x in items]
            clause = f"{field} {operator} {values(items)}"
            clauses.append("not (" + clause + ")" if key.endswith("_exclude") else clause)


def add_ranges(params, clauses, ranges):
    for key, (field, op) in ranges.items():
        if key in params:
            clauses.append(f"{field} {op} {number(params.pop(key))}")


def companies(p, clauses):
    if p.get("startFromCompanyType") == "semantic_description":
        del p["startFromCompanyType"]
    if "company_identifier" in p:
        clauses.append(f"clay.include_company_identifiers({values(p.pop('company_identifier'))})")
    add_fields(p, clauses, {
        "industries": "industry", "industries_exclude": "industry",
        "types": "company_type", "sizes": "company_size", "annual_revenues": "annual_revenue",
        "derived_industries": "ai_industries", "derived_subindustries": "ai_subindustries",
        "derived_subindustries_exclude": "ai_subindustries", "derived_revenue_streams": "ai_revenue_streams",
    })
    add_fields(p, clauses, {"description_keywords": "description", "description_keywords_exclude": "description",
                            "derived_business_types": "ai_business_types"}, "contains")
    add_ranges(p, clauses, {"minimum_member_count": ("estimated_employee_count", ">="),
                           "maximum_member_count": ("estimated_employee_count", "<=")})
    if "semantic_description" in p:
        clauses.append("products_and_services is_similar_to " + values([p.pop("semantic_description")]))

    # Location criteria must refer to the same office. Exclude an account if
    # any eligible office matches a negative filter, even if another doesn't.
    hq = p.pop("location_headquarters_only", False)
    if type(hq) is not bool:
        raise ClayAPIError("location_headquarters_only must be a boolean")
    scope = "is_headquarters = true and " if hq else ""
    include, exclude = [], []
    for key, field in (("country_names", "country_name"), ("location_cities", "city"),
                       ("location_states", "state_or_province"), ("location_regions", "region"),
                       ("location_postal_codes", "postal_code")):
        pos = key if key == "country_names" else key + "_include"
        if pos in p:
            include.append(f"{field} in {values(p.pop(pos))}")
        if key + "_exclude" in p:
            exclude.append(f"{field} in {values(p.pop(key + '_exclude'))}")
    if include:
        clauses.append("locations.any(" + scope + " and ".join(include) + ")")
    if exclude:
        clauses.append("not locations.any(" + scope + "(" + " or ".join(exclude) + "))")


def people(p, clauses):
    if p.get("start_from_method") == "CsvOfCompanies":
        del p["start_from_method"]
    if p.get("result_count") is True:
        del p["result_count"]
    if p.get("job_title_seniority_match_mode") == "exact":
        del p["job_title_seniority_match_mode"]
    past = p.pop("include_past_experiences", False)
    if type(past) is not bool:
        raise ClayAPIError("include_past_experiences must be a boolean")
    role = []
    if "company_identifier" in p:
        ids = p.pop("company_identifier")
        values(ids)
        if past:
            raise ClayAPIError("Clay company identifiers match current employers only")
        # Clay's identifier resolver also matches related companies. For a
        # domain list constrain the actual employer on the matching role.
        if any(norm_linkedin(x) for x in ids):
            if not all(norm_linkedin(x) for x in ids):
                raise ClayAPIError("Search domains and LinkedIn company URLs separately")
            clauses.append(f"clay.filter_to_companies({values(ids)})")
        else:
            role.append("company.domain in " + values([norm_domain(x) for x in ids]))
    add_fields(p, clauses, {"languages": "languages"})
    for place, unit in (("cities", "city"), ("countries", "country"), ("regions", "region"), ("states", "state")):
        field = "location_" + unit
        add_fields(p, clauses, {f"location_{place}_{suffix}": field for suffix in ("include", "exclude")})
    add_fields(p, clauses, {"names": "full_name", "headline_keywords": "headline", "about_keywords": "about"}, "contains")
    if "school_names" in p:
        clauses.append("education.any(school_name in " + values(p.pop("school_names")) + ")")
    add_ranges(p, clauses, {
        "connection_count": ("network_size", ">="), "max_connection_count": ("network_size", "<="),
        "follower_count": ("estimated_follower_count", ">="), "max_follower_count": ("estimated_follower_count", "<="),
    })

    mode = p.pop("job_title_mode", "smart")
    operators = {"smart": "is_similar_to", "contain": "contains", "exact": "in"}
    if mode not in operators:
        raise ClayAPIError(f"Unknown job_title_mode: {mode}")
    add_fields(p, role, {"job_title_keywords": "job_title"}, operators[mode])
    if "job_title_exclude_keywords" in p:
        role.append("not (job_title contains " + values(p.pop("job_title_exclude_keywords")) + ")")
    add_fields(p, role, {"company_sizes": "company.company_size", "company_annual_revenues": "company.annual_revenue",
                         "company_industries_include": "company.industry", "company_industries_exclude": "company.industry"})
    add_fields(p, role, {"company_description_keywords": "company.description",
                         "company_description_keywords_exclude": "company.description",
                         "job_description_keywords": "description"}, "contains")
    for key in ("job_title_seniority_levels", "job_title_seniority_levels_v2"):
        if key in p:
            labels = {s.lower(): s for s in ("Founder", "Owner", "Board Member", "Partner", "C-suite", "VP",
                                             "Director", "Head", "Manager", "Senior", "Mid-level", "Entry", "Unknown")}
            labels["intern"] = "Intern / In Training"
            levels = p.pop(key)
            values(levels)
            role.append("seniority in " + values([labels.get(s.lower(), s) for s in levels]))
    for side, op in (("min", "<="), ("max", ">=")):
        key = f"current_role_{side}_months_since_start_date"
        if key in p:
            n = number(p.pop(key))
            role.append(f"start_date {op} today()" + (f" - interval {n} months" if n else ""))
    if role:
        if not past:
            role.insert(0, "is_current = true")
        clauses.append("experiences.any(" + " and ".join(role) + ")")


def query(entity, inputs, limit=None, *, preview=False):
    p = {k: v for k, v in inputs.items() if v is not None and v != [] and v != ""}
    for flag in ("job_title_include_past_experiences", "job_description_include_past_experiences"):
        if p.get(flag) is False:
            del p[flag]
    raw_limit = p.pop("limit", None)
    if raw_limit is not None:
        number(raw_limit, 1)
    clauses = []
    per_company = None
    if entity == "companies":
        companies(p, clauses)
    elif entity == "people":
        per_company = p.pop("limit_per_company", None)
        people(p, clauses)
    else:
        raise ClayAPIError(f"Unsupported search entity: {entity}")
    if p:
        raise ClayAPIError("Unsupported upgraded search filters: " + ", ".join(sorted(p)))
    result = "select from " + entity
    if clauses:
        result += " where " + " and ".join(clauses)
    if per_company is not None:
        result += f" limit {number(per_company, 1)} by clay_company_id"
    if not preview:
        caps = [number(n, 1) for n in (limit, raw_limit) if n is not None]
        if caps:
            result += f" limit {min(caps)}"
    return result
