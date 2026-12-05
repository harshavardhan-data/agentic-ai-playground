SCOPE_KEYS = {
    "data": {"df"},
    "sql":  {"db_ref", "db_schema_text", "db_context_dict"},
}

def scope_view(sandbox_state: dict, scope: str) -> dict:
    owned = SCOPE_KEYS.get(scope, set())
    reserved = set().union(*SCOPE_KEYS.values())
    return {k: v for k, v in sandbox_state.items()
            if k in owned}