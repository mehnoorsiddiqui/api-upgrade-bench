"""Normalize Checkout.com's published spec into a generator input.

Checkout.com's spec fails `apimatic api validate` with blocking errors, and APIMatic's generator crashes on it
("An unexpected error occurred"). These rules fix those problems. None removes an endpoint, a schema or a property:
they only correct the spec's structure.

1. drop_stray_mapping: PaymentRequestSource's discriminator mapping names `swish`, whose schema is not one of the
   union's 38 members. This is what crashes the generator.
2. accept_headers: Accept header parameters are removed (the generator sets Accept itself).
3. union_discriminators: a discriminator mapping on a plain object becomes a oneOf of the mapped schemas; on an
   object that is itself a mapped subtype (or whose field is an enum) the discriminator is dropped instead.
4. tag_case: tags that differ only in case become one tag.
5. scope_names: OAuth scope names with spaces get underscores.
6. schema_titles: titles on top-level component schemas are dropped (they clash; names come from the keys).
"""

from __future__ import annotations

import copy

UNION = "PaymentRequestSource"
METHODS = ("get", "post", "put", "patch", "delete")


def drop_stray_mapping(spec: dict, report: dict) -> None:
    union = spec["components"]["schemas"][UNION]
    members = {member["$ref"] for member in union["oneOf"]}
    mapping = union["discriminator"]["mapping"]
    stray = [name for name, ref in mapping.items() if ref not in members]
    if stray != ["swish"]:
        raise ValueError(f"{UNION}: expected only 'swish' outside the oneOf, found {stray}")
    del mapping["swish"]
    report["stray_mapping"] = stray


def _walk(node, path, visit):
    if isinstance(node, dict):
        visit(node, path)
        for key, value in list(node.items()):
            _walk(value, f"{path}/{key}", visit)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _walk(value, f"{path}/{index}", visit)


def accept_headers(spec: dict, report: dict) -> None:
    removed = []
    for path, item in spec["paths"].items():
        for key in ["parameters"] + [m for m in item if m in METHODS]:
            holder = item if key == "parameters" else item[key]
            params = holder.get("parameters")
            if not isinstance(params, list):
                continue
            keep = [p for p in params if not (isinstance(p, dict) and p.get("in") == "header" and p.get("name", "").lower() == "accept")]
            if len(keep) != len(params):
                holder["parameters"] = keep
                removed.append(f"{path} {key}")
    report["accept_headers"] = removed


def union_discriminators(spec: dict, report: dict) -> None:
    changed = []

    def to_union(node, path):
        discriminator = node.get("discriminator")
        if not (isinstance(discriminator, dict) and isinstance(discriminator.get("mapping"), dict)):
            return
        if any(k in node for k in ("oneOf", "anyOf", "allOf")):
            return
        prop = node.get("properties", {}).get(discriminator.get("propertyName"), {})
        parts = path.split("/")
        names_itself = (len(parts) == 4 and parts[1:3] == ["components", "schemas"]
                        and f"#/components/schemas/{parts[3]}" in discriminator["mapping"].values())
        if names_itself or (isinstance(prop, dict) and prop.get("enum")):
            del node["discriminator"]
            changed.append(f"subtype discriminator dropped {path}")
            return
        refs = list(dict.fromkeys(discriminator["mapping"].values()))
        description = node.get("description")
        node.clear()
        node["oneOf"] = [{"$ref": ref} for ref in refs]
        node["discriminator"] = discriminator
        if description:
            node["description"] = description
        changed.append(f"mapping to oneOf {path}")

    _walk(spec, "", to_union)
    # issuing: the subtypes are allOf models without the discriminator field
    schema = spec.get("components", {}).get("schemas", {}).get("update-card-response")
    if isinstance(schema, dict) and schema.pop("discriminator", None):
        changed.append("subtype discriminator dropped /components/schemas/update-card-response")
    report["union_discriminators"] = changed


def tag_case(spec: dict, report: dict) -> None:
    canonical = {}
    for tag in spec.get("tags", []):
        canonical.setdefault(tag["name"].lower(), tag["name"])
    retagged = []
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if isinstance(op, dict) and "tags" in op:
                tags = [canonical.setdefault(t.lower(), t) for t in op["tags"]]
                if tags != op["tags"]:
                    retagged.append(f"{method.upper()} {path}")
                op["tags"] = tags
    seen, tags, merged = set(), [], []
    for tag in spec.get("tags", []):
        if tag["name"].lower() in seen:
            merged.append(tag["name"])
            continue
        seen.add(tag["name"].lower())
        tags.append(tag)
    if "tags" in spec:
        spec["tags"] = tags
    report["tag_case"] = {"operations_retagged": retagged, "tags_merged": merged}


def scope_names(spec: dict, report: dict) -> None:
    renamed = {}
    for scheme in spec.get("components", {}).get("securitySchemes", {}).values():
        for flow in scheme.get("flows", {}).values():
            scopes = flow.get("scopes", {})
            for name in list(scopes):
                if " " in name:
                    renamed[name] = name.replace(" ", "_")
                    scopes[renamed[name]] = scopes.pop(name)

    def fix(requirements):
        for requirement in requirements or []:
            for scheme, scopes in requirement.items():
                requirement[scheme] = [renamed.get(s, s) for s in scopes]

    fix(spec.get("security"))
    for item in spec["paths"].values():
        for op in item.values():
            if isinstance(op, dict):
                fix(op.get("security"))
    report["scope_names"] = renamed


def schema_titles(spec: dict, report: dict) -> None:
    dropped = 0
    for schema in spec.get("components", {}).get("schemas", {}).values():
        if isinstance(schema, dict) and "title" in schema:
            del schema["title"]
            dropped += 1
    report["schema_titles"] = dropped


RULES = (drop_stray_mapping, accept_headers, union_discriminators, tag_case, scope_names, schema_titles)


def normalize(snapshot: dict) -> tuple[dict, dict]:
    """Returns the normalized copy of the snapshot and a report of what each rule changed."""
    spec = copy.deepcopy(snapshot)
    report: dict = {}
    for rule in RULES:
        rule(spec, report)
    return spec, report
