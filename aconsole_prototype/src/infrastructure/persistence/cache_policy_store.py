"""The caching policy of each project in ``system_settings`` (key ``cache_policy:<project>``).

A save names the revision it was based on; another tab that saved in between
makes it fail instead of losing that change. A value that cannot be read (a
newer version, a damaged value) gives the defaults, so the daemon still starts.
"""

from __future__ import annotations

import msgspec

from application.use_cases.cache_policy import POLICY_VERSION, CachePolicy, PolicyError, validate
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_PREFIX = "cache_policy:"
_DECODER = msgspec.json.Decoder(CachePolicy)


class StalePolicy(PolicyError):
    """The policy changed since the revision the save was based on."""


def read_policy(settings: ProjectRegistryQuery, project: str) -> CachePolicy:
    raw = read_value(settings, _PREFIX + project)
    if raw is None:
        return CachePolicy()
    try:
        policy = _DECODER.decode(raw)
    except msgspec.DecodeError:
        return CachePolicy()
    return policy if policy.version == POLICY_VERSION else CachePolicy()


def save_policy(
    settings: ProjectRegistryQuery, project: str, policy: CachePolicy, expected_rev: int,
) -> CachePolicy:
    current = read_policy(settings, project)
    if current.rev != expected_rev:
        raise StalePolicy("The caching settings were changed in another tab; read them again")
    saved = msgspec.structs.replace(validate(policy), rev=current.rev + 1,
                                    version=POLICY_VERSION)
    write_value(settings, _PREFIX + project, msgspec.json.encode(saved).decode())
    return saved
