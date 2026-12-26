"""The compose file and the example environment have to agree with the code.

A setting the code reads but compose does not forward looks configurable and silently is not,
which is worse than not offering it: the deployer edits `.env`, restarts, and sees no change.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
SOURCES = list((ROOT / "src" / "cvscan").rglob("*.py"))

#: Read by compose itself rather than by the process it starts.
COMPOSE_ONLY = {
    "CVSCAN_UID",
    "CVSCAN_GID",
    "CVSCAN_CVS_DIR",
    "CVSCAN_CONFIG_DIR",
    "CVSCAN_BIND",
    "CVSCAN_API_PORT",
    "CVSCAN_WEB_PORT",
}
#: Read by the web app in `web/` (TypeScript) rather than by the Python package.
READ_BY_THE_WEB_APP = {
    "CVSCAN_WEB_SECRET",
    "CVSCAN_API_URL",
    "CVSCAN_UI_PASSWORD",
    "CVSCAN_WEB_ORIGIN",
    "CVSCAN_TRUST_PROXY",
}
WEB_SOURCES = [path for path in (ROOT / "web" / "src").rglob("*.ts") if not path.name.endswith(".test.ts")]
#: The bind address, which compose sets on the command line instead: a container that published a
#: port has to listen on every interface, so this is not a knob a deployer should reach for.
SET_ON_THE_COMMAND_LINE = {"CVSCAN_API_HOST"}
#: Written by cvscan for a process it starts, not read from a deployer's environment. The chat
#: agent's search bridge address is chosen per run and passed to the agent's shell; forwarding it
#: through compose would offer a deployer a knob that means nothing.
SET_BY_CVSCAN = {"CVSCAN_SEARCH_URL"}
#: Read by a one-off command (`cvscan admin create`, scripted), never by the running services: a
#: password forwarded into the containers would sit in their environment for nothing.
ONE_OFF_COMMANDS = {"CVSCAN_ADMIN_PASSWORD"}


def _names(text: str) -> set[str]:
    return set(re.findall(r"CVSCAN_[A-Z_]+", text))


def test_every_setting_the_code_reads_is_forwarded_by_compose():
    read_by_code = {name for source in SOURCES for name in _names(source.read_text(encoding="utf-8"))}
    assert read_by_code, "no settings found; the pattern or the layout changed"
    missing = sorted(read_by_code - _names(COMPOSE) - SET_ON_THE_COMMAND_LINE - SET_BY_CVSCAN - ONE_OFF_COMMANDS)
    assert not missing, f"read by the code but never reaches a container: {missing}"


def test_bind_addresses_are_set_on_the_command_line_not_left_to_a_default():
    """The default is localhost, which a published port cannot reach into."""
    assert COMPOSE.count('"--host", "0.0.0.0"') == 1


def test_every_setting_the_example_offers_is_real():
    documented = _names(ENV_EXAMPLE) - COMPOSE_ONLY - READ_BY_THE_WEB_APP
    read_by_code = {name for source in SOURCES for name in _names(source.read_text(encoding="utf-8"))}
    unknown = sorted(documented - read_by_code)
    assert not unknown, f"offered in .env.example but read nowhere: {unknown}"


def test_the_web_apps_own_settings_are_read_by_it_and_reach_its_container():
    read_by_web = {name for source in WEB_SOURCES for name in _names(source.read_text(encoding="utf-8"))}
    assert read_by_web >= READ_BY_THE_WEB_APP, READ_BY_THE_WEB_APP - read_by_web
    missing = sorted(read_by_web - _names(COMPOSE))
    assert not missing, f"read by the web app but never reaches its container: {missing}"


def test_every_indexed_list_field_has_a_table_and_a_model_field():
    """`TOKEN_TABLES` drives the writes and the filters; the DDL is written by hand.

    A row without its table would fail at ingest time, and a table name that is not a field of
    `ExtractedCV` would fail on the `getattr` that reads the values out.
    """
    from cvscan.models import ExtractedCV
    from cvscan.search import TOKEN_TABLES
    from cvscan.store import SCHEMA

    for table, column in TOKEN_TABLES.items():
        assert f"CREATE TABLE IF NOT EXISTS {table} (" in SCHEMA, table
        assert f"{column}_norm" in SCHEMA, column
        assert table in ExtractedCV.model_fields, table
