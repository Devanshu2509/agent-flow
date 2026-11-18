from alembic import command

from tests.integration.conftest import alembic_config


def test_migrations_upgrade_downgrade_upgrade(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_models_match_latest_migration(database_url: str) -> None:
    command.check(alembic_config(database_url))
