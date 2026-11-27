"""Bind statement references to scope groups using explicit note evidence."""
from __future__ import annotations


def bind_references(references, columns, indexed, main_label=""):
    scopes = list(dict.fromkeys(column.get("scope") for column in columns if column.get("scope") not in (None, "", "未知")))
    mapping = {}
    for reference in references:
        note_scopes = {scope for (scope, path) in indexed if path == reference and scope in scopes}
        if not note_scopes and reference[1] is None:
            note_scopes = {scope for (scope, path) in indexed
                           if path[0] == reference[0] and path[1] is not None and scope in scopes}
        if len(note_scopes) > 1 and main_label:
            normalized = "".join(main_label.split())
            exact = {scope for (scope, path), heads in indexed.items() if path == reference and scope in note_scopes
                     and any("".join(head.get("title", "").split()) == normalized for head in heads)}
            if exact:
                note_scopes = exact
        if len(note_scopes) == 1:
            mapping[reference] = next(iter(note_scopes))
        elif len(references) == 1 and len(scopes) == 1 and not note_scopes:
            # A single statement scope does not establish the note's scope.
            mapping[reference] = scopes[0] if not any(path == reference for _, path in indexed) else None
        else:
            mapping[reference] = None
    return mapping
