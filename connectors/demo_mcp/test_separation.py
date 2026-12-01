from pathlib import Path


def test_core_has_no_demo_schema_literals() -> None:
    root = Path(__file__).resolve().parents[2]
    core_roots = (root / "backend" / "app", root / "frontend" / "src", root / "shared" / "contracts")
    forbidden = (
        "demo_crm", "demo_erp", "demo_hrms", "opportunities", "purchase_order_lines",
        "absence_records", "sales_order_lines", "sales_orders", "inventory_items",
        "org_units", "workers", "annual_compensation", "lead_source", "estimated_value",
    )
    files = [path for directory in core_roots for path in directory.rglob("*") if path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".json"}]
    hits = [(path, token) for path in files for token in forbidden if token in path.read_text(encoding="utf-8")]
    assert not hits, f"Demonstration schema leaked into reusable core: {hits}"


def test_connector_uses_reflection_not_demo_table_lists() -> None:
    source = Path(__file__).with_name("data_access.py").read_text(encoding="utf-8")
    assert "get_table_names()" in source
    assert "get_columns(" in source
    assert "get_foreign_keys(" in source
    assert "opportunities" not in source
