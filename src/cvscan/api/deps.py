"""Settings and the `Depends` providers every route draws on.

Each provider is the key a test or a deployment overrides through `app.dependency_overrides`,
so these function objects are part of the package's contract.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import IO, Annotated

from fastapi import Depends, HTTPException

from ..chat import Agent, ChatSettings
from ..extract import (
    DEFAULT_EFFORT,
    DEFAULT_MAX_TOKENS,
    Backend,
    Effort,
    Extractor,
    build_extractor,
    chosen_model,
    configured_backend,
)
from ..models import Candidate
from ..research import Researcher
from ..similar import Embedder, Vectorise
from ..sso import Provider, SsoSettings
from ..store import Store, StoreError
from .demo import demo_enabled

#: Largest upload accepted per file, in MB, unless `CVSCAN_MAX_UPLOAD_MB` says otherwise.
DEFAULT_MAX_UPLOAD_MB = 32


@dataclass(frozen=True, slots=True)
class Settings:
    db: Path
    #: Directory that server-side ingest paths must stay inside. None disables path ingest.
    cv_root: Path | None
    backend: Backend
    model: str
    effort: Effort
    max_tokens: int
    #: Largest upload accepted per file, in bytes.
    max_upload_bytes: int
    #: Shared secret every request must carry once set. None leaves the service open, which is
    #: only safe while it is bound to the loopback interface.
    api_token: str | None
    #: The public demo (`CVSCAN_DEMO`): every request but a read of a listed route is refused.
    #: See `cvscan.api.demo`.
    demo: bool = False
    #: `CVSCAN_ACCOUNTS=required`: personal accounts are a requirement of this deployment, so a
    #: database without any is refused rather than served with the shared password. See
    #: `cvscan.api.access`.
    accounts_required: bool = False
    #: Single sign-on (`cvscan.sso.SsoSettings.from_env`), None when not set up. Half set up stops the boot.
    sso: SsoSettings | None = None


def accounts_required() -> bool:
    """`CVSCAN_ACCOUNTS`: `required`, or empty / `auto` (accounts switch on with the first admin)."""
    value = (os.environ.get("CVSCAN_ACCOUNTS") or "auto").strip().casefold()
    if value not in {"auto", "required"}:
        raise ValueError(f"CVSCAN_ACCOUNTS must be 'auto' or 'required', not {value!r}")
    return value == "required"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Read configuration from the environment, rejecting bad values.

    An unknown backend or effort raises here rather than quietly picking a default, so a typo
    in a deployment is a failure instead of every CV going through the wrong path. Called from
    the app's lifespan as well as per request, so that failure happens at boot.
    """
    # `or`, not a get() default, throughout: compose passes variables that are unset in .env
    # through as empty strings, and `Backend("")` would be a boot failure rather than a default.
    root = os.environ.get("CVSCAN_CV_ROOT", "")
    return Settings(
        db=Path(os.environ.get("CVSCAN_DB") or "cvscan.db"),
        cv_root=Path(root).resolve() if root else None,
        backend=configured_backend(),
        model=chosen_model(),
        effort=Effort(os.environ.get("CVSCAN_EFFORT") or DEFAULT_EFFORT),
        max_tokens=int(os.environ.get("CVSCAN_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
        max_upload_bytes=int(os.environ.get("CVSCAN_MAX_UPLOAD_MB") or DEFAULT_MAX_UPLOAD_MB) * 1024 * 1024,
        api_token=os.environ.get("CVSCAN_API_TOKEN") or None,
        demo=demo_enabled(),
        accounts_required=accounts_required(),
        sso=SsoSettings.from_env(),
    )


def get_store(settings: Annotated[Settings, Depends(get_settings)]) -> Store:
    """The service owns its database file, so it creates one on first run -- but it will not
    create the *directory*: a wrong mount path must fail loudly rather than write into the
    container's ephemeral layer and lose everything on restart."""
    try:
        return Store(settings.db, create_parents=False)
    except StoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def get_extractor(settings: Annotated[Settings, Depends(get_settings)]) -> Extractor:
    """Overridable in tests and deployments that supply their own extraction."""
    return build_extractor(
        settings.backend,
        model=settings.model,
        effort=settings.effort.value,
        max_tokens=settings.max_tokens,
    )


def get_chat_settings() -> ChatSettings:
    """Where the chat model lives. Read per request, so a restart is not needed to point it elsewhere."""
    return ChatSettings.from_env()


def get_agent() -> Agent | None:
    """The chat runtime, or None to let each turn open and close its own.

    None is the right default for a REST service: turns arrive on unrelated connections, and a
    runtime held between them would be shared by every caller. Overridden in tests, and by a
    deployment that keeps one open per worker.
    """
    return None


def get_researcher() -> Researcher:
    """What a dossier is made from. Overridable so tests can research without a network."""
    return Researcher()


def get_embedder() -> Vectorise:
    """Where vectors come from. Overridable for the same reason."""
    return Embedder.from_env()


@lru_cache(maxsize=1)
def _provider(settings: SsoSettings) -> Provider:
    # One per configuration, kept for the process: it caches the provider's discovery document and
    # signing keys.
    return Provider(settings)


def get_sso(settings: Annotated[Settings, Depends(get_settings)]) -> Provider | None:
    """The single sign-on provider, or None when it is not set up. Overridable in tests."""
    return _provider(settings.sso) if settings.sso is not None else None


StoreDep = Annotated[Store, Depends(get_store)]
SsoDep = Annotated[Provider | None, Depends(get_sso)]
ExtractorDep = Annotated[Extractor, Depends(get_extractor)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ChatSettingsDep = Annotated[ChatSettings, Depends(get_chat_settings)]
AgentDep = Annotated[Agent | None, Depends(get_agent)]
ResearcherDep = Annotated[Researcher, Depends(get_researcher)]
EmbedderDep = Annotated[Vectorise, Depends(get_embedder)]


def file_chunks(handle: IO[bytes], size: int = 1 << 20) -> Iterator[bytes]:
    """A file as a stream, closed when it ends -- including when the caller hangs up mid-download."""
    with handle:
        while block := handle.read(size):
            yield block


def require_candidate(store: Store, candidate_id: str) -> Candidate:
    """The candidate by that id, or a 404 naming it.

    Every route that hangs something off a candidate -- a tag, a dossier, a question -- checks
    first, so a mistyped id cannot leave an annotation attached to nobody.
    """
    candidate = store.get(candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}")
    return candidate
