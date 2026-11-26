# SANA database migrations

Migrations are append-only and must be reviewed before deployment. Apply with `alembic upgrade head`; never use `Base.metadata.create_all()` as a production schema migration. Back up the database before production migrations and test both upgrade and restore on a staging copy.
