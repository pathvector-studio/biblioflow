"""Metadata plugins (specs/plugin-stage2-metadata.md): containers the administrator adds that fill empty fields.

``config`` parses ``METADATA_PLUGINS`` (imported by ``app.core.config``, so it must not import it back);
``client`` builds the query, calls one plugin and checks its answer (slice S2, no database access).
"""
