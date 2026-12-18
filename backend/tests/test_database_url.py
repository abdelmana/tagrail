"""Kubernetes gives the database URL, user and password apart (DATABASE_URL, DATABASE_USER, DATABASE_PASSWORD)."""
from app.config import Settings


def test_credentials_are_inserted_escaped():
    s = Settings(database_url="postgresql://db.example.com:5432/tagrail?sslmode=require", database_user="tagrail",
                 database_password="p@ss/w:rd?#%")
    url = s.sqlalchemy_url()
    assert (url.username, url.password, url.host, url.port, url.database) == (
        "tagrail", "p@ss/w:rd?#%", "db.example.com", 5432, "tagrail")
    assert url.query == {"sslmode": "require"}
    assert "p@ss" not in str(url)  # masked when logged
    rendered = url.render_as_string(hide_password=False)
    assert rendered.startswith("postgresql+psycopg2://tagrail:p%40ss%2Fw%3Ard%3F%23%25@db.example.com:5432/tagrail")


def test_url_alone_and_postgres_scheme():
    assert Settings(database_url="postgres://u:p@h/db").sqlalchemy_url().drivername == "postgresql+psycopg2"
    url = Settings(database_url="postgresql+psycopg2://u:old@h/db", database_password="new").sqlalchemy_url()
    assert (url.username, url.password) == ("u", "new")


def test_schema_goes_to_search_path_and_is_validated():
    import pytest
    from pydantic import ValidationError

    assert Settings().pg_options() == "-c timezone=UTC"
    assert Settings(database_schema="tagrail").pg_options() == "-c timezone=UTC -c search_path=tagrail"
    for bad in ("Tagrail", "tag-wise", "x; drop", "1abc", "a" * 64):
        with pytest.raises(ValidationError):
            Settings(database_schema=bad)


def test_verify_full_defaults_to_the_rds_bundle():
    from app.config import RDS_CA_BUNDLE

    assert RDS_CA_BUNDLE.is_file()  # backend/certs, copied into the image
    url = Settings(database_url="postgresql://h:5432/tagrail?sslmode=verify-full").sqlalchemy_url()
    assert url.query["sslrootcert"] == str(RDS_CA_BUNDLE)
    url = Settings(database_url="postgresql://h/db?sslmode=verify-full&sslrootcert=/x.pem").sqlalchemy_url()
    assert url.query["sslrootcert"] == "/x.pem"  # an explicit file wins
    assert "sslrootcert" not in Settings(database_url="postgresql://h/db?sslmode=require").sqlalchemy_url().query
