"""The sources' names by id, for an answer that says who stated something."""


def _source_names() -> dict[str, str]:
    from app.db.arcadedb import run_sql
    try:
        return {r["id"]: r.get("name") for r in run_sql("SELECT id, name FROM Source")}
    except Exception:  # noqa: BLE001 - a name is a nicety, the id is the fact
        return {}
