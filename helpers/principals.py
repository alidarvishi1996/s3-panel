def role_user_arns(statements):
    """Collect explicit AWS principals for the panel's per-user role list."""
    if isinstance(statements, dict):
        statements = [statements]
    if not isinstance(statements, list):
        return set()

    users = set()
    for statement in statements:
        if not isinstance(statement, dict) or statement.get("Effect") != "Allow":
            continue
        principal = statement.get("Principal")
        if not isinstance(principal, dict):
            continue
        entries = principal.get("AWS")
        if isinstance(entries, str):
            entries = [entries]
        if isinstance(entries, list):
            users.update(arn for arn in entries if isinstance(arn, str) and ":user/" in arn)
    return users
