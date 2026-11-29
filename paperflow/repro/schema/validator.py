"""A standard-library validator for the subset of JSON Schema 2020-12 that the S9 schemas use.

Supported keywords: type (incl. lists), const, enum, required, properties, additionalProperties (bool or schema),
patternProperties, propertyNames, items (schema), minItems, maxItems, uniqueItems, minLength, maxLength, pattern,
minimum, maximum, exclusiveMinimum, exclusiveMaximum, minProperties, anyOf, oneOf, allOf, not, if/then/else,
$ref to '#/...' (recursion allowed) and $defs.  Annotations (title, description, $comment, $schema, default,
examples) are ignored.  A oneOf whose branches all fix properties.schema.const is resolved by the instance's
"schema" field, so errors name the selected branch instead of "matches none".

    errors(instance, schema) -> ["$.path: message", ...]   (empty = valid)

No third-party package is needed, so the same file runs inside an agent sandbox (kit/ai4r_schema/validator.py).
"""
from __future__ import annotations

import math
import re

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
_ANNOTATIONS = {"title", "description", "$comment", "$schema", "$id", "default", "examples", "$defs", "definitions"}
_PATTERN_CACHE: dict = {}


def _is_type(x, t: str) -> bool:
    if t == "number":
        return isinstance(x, (int, float)) and not isinstance(x, bool) and not (isinstance(x, float) and math.isnan(x))
    if t == "integer":
        return (isinstance(x, int) and not isinstance(x, bool)) or (isinstance(x, float) and x.is_integer())
    if t not in _TYPES:
        raise ValueError(f"unknown type {t!r} in schema")
    return isinstance(x, _TYPES[t])


def _rx(p: str):
    r = _PATTERN_CACHE.get(p)
    if r is None:
        r = _PATTERN_CACHE[p] = re.compile(p)
    return r


def _resolve(root: dict, ref: str) -> dict:
    if not ref.startswith("#"):
        raise ValueError(f"unsupported $ref {ref!r} (only '#/...')")
    node = root
    for part in [p for p in ref[1:].split("/") if p]:
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def _canon(x):
    """Hashable form for uniqueItems (1 and 1.0 equal, True distinct from 1)."""
    if isinstance(x, bool):
        return ("b", x)
    if isinstance(x, (int, float)):
        return ("n", float(x))
    if isinstance(x, list):
        return ("l", tuple(_canon(v) for v in x))
    if isinstance(x, dict):
        return ("d", tuple(sorted((k, _canon(v)) for k, v in x.items())))
    return ("o", x)


def _branch_const(s: dict):
    props = s.get("properties") if isinstance(s, dict) else None
    if isinstance(props, dict) and isinstance(props.get("schema"), dict) and "const" in props["schema"]:
        return props["schema"]["const"]
    return None


def errors(inst, schema: dict, root: dict | None = None, path: str = "$", limit: int = 200) -> list:
    """All errors of `inst` against `schema` as "path: message" strings (at most `limit`)."""
    root = schema if root is None else root
    out: list = []

    def err(p, msg):
        if len(out) < limit:
            out.append(f"{p}: {msg}")

    def ok(x, s, p) -> bool:
        return not errors(x, s, root, p, limit=1)

    def walk(x, s, p, depth=0):
        if len(out) >= limit:
            return
        if depth > 200:
            err(p, "schema recursion too deep")
            return
        if s is True or s == {}:
            return
        if s is False:
            err(p, "no value allowed here")
            return
        if "$ref" in s:
            walk(x, _resolve(root, s["$ref"]), p, depth + 1)
            rest = {k: v for k, v in s.items() if k != "$ref" and k not in _ANNOTATIONS}
            if rest:
                walk(x, rest, p, depth + 1)
            return
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if not any(_is_type(x, t) for t in ts):
                err(p, f"expected {'/'.join(ts)}, got {type(x).__name__}")
                return
        if "const" in s and not (x == s["const"] and type(x) is type(s["const"])
                                 or (_is_type(x, "number") and _is_type(s["const"], "number") and x == s["const"])):
            err(p, f"must be {s['const']!r}")
        if "enum" in s and not any(x == e and (isinstance(x, bool) == isinstance(e, bool)) for e in s["enum"]):
            err(p, f"{x!r} is not one of {s['enum']}")
        if isinstance(x, str):
            if len(x) < s.get("minLength", 0):
                err(p, f"shorter than {s['minLength']} characters")
            if "maxLength" in s and len(x) > s["maxLength"]:
                err(p, f"longer than {s['maxLength']} characters")
            if "pattern" in s and not _rx(s["pattern"]).search(x):
                err(p, f"{x[:80]!r} does not match {s['pattern']!r}")
        if _is_type(x, "number"):
            if "minimum" in s and x < s["minimum"]:
                err(p, f"{x} < minimum {s['minimum']}")
            if "maximum" in s and x > s["maximum"]:
                err(p, f"{x} > maximum {s['maximum']}")
            if "exclusiveMinimum" in s and x <= s["exclusiveMinimum"]:
                err(p, f"{x} <= exclusiveMinimum {s['exclusiveMinimum']}")
            if "exclusiveMaximum" in s and x >= s["exclusiveMaximum"]:
                err(p, f"{x} >= exclusiveMaximum {s['exclusiveMaximum']}")
        if isinstance(x, dict):
            for k in s.get("required", []):
                if k not in x:
                    err(p, f"missing required property {k!r}")
            if "minProperties" in s and len(x) < s["minProperties"]:
                err(p, f"fewer than {s['minProperties']} properties")
            props = s.get("properties", {})
            pats = s.get("patternProperties", {})
            addl = s.get("additionalProperties", True)
            pn = s.get("propertyNames")
            for k, v in x.items():
                if pn is not None:
                    for e in errors(k, pn, root, f"{p}.{k}<name>", limit=1):
                        err(f"{p}", f"property name {k!r} invalid ({e.split(': ', 1)[-1]})")
                matched = False
                if k in props:
                    matched = True
                    walk(v, props[k], f"{p}.{k}", depth + 1)
                for pat, sub in pats.items():
                    if _rx(pat).search(k):
                        matched = True
                        walk(v, sub, f"{p}.{k}", depth + 1)
                if not matched:
                    if addl is False:
                        err(p, f"unexpected property {k!r}")
                    elif isinstance(addl, dict):
                        walk(v, addl, f"{p}.{k}", depth + 1)
        if isinstance(x, list):
            if len(x) < s.get("minItems", 0):
                err(p, f"fewer than {s['minItems']} items")
            if "maxItems" in s and len(x) > s["maxItems"]:
                err(p, f"more than {s['maxItems']} items")
            if s.get("uniqueItems"):
                seen = set()
                for i, v in enumerate(x):
                    c = _canon(v)
                    if c in seen:
                        err(f"{p}[{i}]", "duplicate item")
                    seen.add(c)
            if isinstance(s.get("items"), dict) or isinstance(s.get("items"), bool):
                for i, v in enumerate(x):
                    walk(v, s["items"], f"{p}[{i}]", depth + 1)
        if "allOf" in s:
            for sub in s["allOf"]:
                walk(x, sub, p, depth + 1)
        if "anyOf" in s:
            if not any(ok(x, alt, p) for alt in s["anyOf"]):
                detail = [errors(x, alt, root, p, limit=3) for alt in s["anyOf"]]
                # closest branch: one whose type fits the instance (its errors are deeper), then the fewest errors
                best = min(detail, key=lambda d: (any(e.startswith(f"{p}: expected ") for e in d), len(d))) \
                    if detail else []
                err(p, "matches none of anyOf" + (f" (closest: {'; '.join(best)})" if best else ""))
        if "oneOf" in s:
            alts = s["oneOf"]
            consts = [_branch_const(a) for a in alts]
            if isinstance(x, dict) and all(c is not None for c in consts):
                sel = [a for a, c in zip(alts, consts) if c == x.get("schema")]
                if not sel:
                    err(p, f"schema {x.get('schema')!r} is not one of {consts}")
                else:
                    walk(x, sel[0], p, depth + 1)
            else:
                n = sum(1 for alt in alts if ok(x, alt, p))
                if n != 1:
                    err(p, f"matches {n} of oneOf (exactly one required)")
        if "not" in s and ok(x, s["not"], p):
            err(p, "matches a forbidden schema ('not')")
        if "if" in s:
            if ok(x, s["if"], p):
                if "then" in s:
                    walk(x, s["then"], p, depth + 1)
            elif "else" in s:
                walk(x, s["else"], p, depth + 1)

    walk(inst, schema, path)
    return out
