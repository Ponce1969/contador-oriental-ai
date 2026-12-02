"""Migración 031 - Tablas de noticias financieras curadas y fuentes RSS."""

from __future__ import annotations

from typing import Any


def _is_sqlalchemy_db(db: Any) -> bool:
    """True when db is a SQLAlchemy Session/Connection."""
    return hasattr(db, "begin") or "sqlalchemy" in type(db).__module__


def _exec(db: Any, sql: str) -> Any:
    """Execute SQL on either raw psycopg2 cursor adapter or SQLAlchemy."""
    if _is_sqlalchemy_db(db):
        from sqlalchemy import text

        return db.execute(text(sql))
    return db.execute(sql)


def up(db: Any) -> None:
    """Crear tablas news_sources, financial_briefs y family_brief_dismissals."""
    _exec(
        db,
        """
        CREATE TABLE IF NOT EXISTS news_sources (
            id SERIAL PRIMARY KEY,
            name VARCHAR(120) NOT NULL,
            source_type VARCHAR(20) NOT NULL,
            feed_url VARCHAR(500) NOT NULL UNIQUE,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        )
        """,
    )

    _exec(
        db,
        """
        CREATE TABLE IF NOT EXISTS financial_briefs (
            id SERIAL PRIMARY KEY,
            external_id VARCHAR(255) NOT NULL UNIQUE,
            category VARCHAR(30) NOT NULL DEFAULT 'general',
            headline VARCHAR(200) NOT NULL,
            impact_line VARCHAR(280) NOT NULL,
            official_source_name VARCHAR(120),
            official_url VARCHAR(500),
            creator_name VARCHAR(120),
            creator_video_title VARCHAR(300),
            creator_video_url VARCHAR(500),
            published_at TIMESTAMP NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        )
        """,
    )

    _exec(
        db,
        """
        CREATE INDEX IF NOT EXISTS idx_financial_briefs_expires_at
            ON financial_briefs (expires_at)
        """,
    )
    _exec(
        db,
        """
        CREATE INDEX IF NOT EXISTS idx_financial_briefs_category
            ON financial_briefs (category)
        """,
    )
    _exec(
        db,
        """
        CREATE INDEX IF NOT EXISTS idx_financial_briefs_published_at
            ON financial_briefs (published_at)
        """,
    )

    _exec(
        db,
        """
        CREATE TABLE IF NOT EXISTS family_brief_dismissals (
            id SERIAL PRIMARY KEY,
            familia_id INTEGER NOT NULL REFERENCES familias(id) ON DELETE CASCADE,
            brief_id INTEGER NOT NULL REFERENCES financial_briefs(id) ON DELETE CASCADE,
            dismissed_at TIMESTAMP NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_family_brief_dismissal UNIQUE (familia_id, brief_id)
        )
        """,
    )
    _exec(
        db,
        """
        CREATE INDEX IF NOT EXISTS idx_family_brief_dismissals_familia
            ON family_brief_dismissals (familia_id)
        """,
    )

    _exec(
        db,
        """
        INSERT INTO news_sources (name, source_type, feed_url, active)
        VALUES
            (
                'MEF Uruguay',
                'official',
                'https://www.youtube.com/feeds/videos.xml?channel_id=UCu6vr8WRDa_4vxKeZZS7sxg',
                TRUE
            ),
            (
                'Neurona News',
                'creator',
                'https://www.youtube.com/feeds/videos.xml?channel_id=UCE6qFi3uDmbxTJqQutMdfLw',
                TRUE
            ),
            (
                'Gastón Pérez - Finanzas Personales',
                'creator',
                'https://www.youtube.com/feeds/videos.xml?channel_id=UC7e0Vos7HfCaq257UBc6f6g',
                TRUE
            )
        ON CONFLICT (feed_url) DO NOTHING
        """,
    )
    print("✅ Tablas de noticias financieras creadas y fuentes iniciales cargadas")


def down(db: Any) -> None:
    """Revertir tablas de noticias financieras."""
    _exec(db, "DROP TABLE IF EXISTS family_brief_dismissals")
    _exec(db, "DROP TABLE IF EXISTS financial_briefs")
    _exec(db, "DROP TABLE IF EXISTS news_sources")
    print("↩️ Tablas de noticias financieras eliminadas")
