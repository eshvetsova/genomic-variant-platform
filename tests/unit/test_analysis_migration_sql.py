from io import StringIO

from alembic import command
from alembic.config import Config


def test_alembic_offline_upgrade_includes_analysis_schema(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://test:test@localhost/test_db")
    sql = StringIO()
    config = Config(output_buffer=sql)
    config.set_main_option("script_location", "migrations")

    command.upgrade(config, "head", sql=True)

    generated_sql = sql.getvalue()
    assert "CREATE TABLE annotations" in generated_sql
    assert "ADD COLUMN annotation_completed" in generated_sql
    assert "SET annotation_completed = true" in generated_sql
    assert "ADD COLUMN assembly" in generated_sql
    assert "uq_annotations_classification" in generated_sql
    assert "ADD COLUMN coordinate_source" in generated_sql
    assert "coordinate_source = 'position_vcf' WHERE assembly IS NOT NULL" in generated_sql
