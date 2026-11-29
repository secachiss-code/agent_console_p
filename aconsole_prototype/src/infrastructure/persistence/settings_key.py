from collections.abc import Callable

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type ReadPassword = Callable[[str, str], str | None]


def load_settings_key(read: ReadPassword | None = None) -> str:
    try:
        if read is None:
            from keyring import get_password  # pyright: ignore[reportMissingModuleSource]

            read = get_password
        key = read("aconsole", "settings-db")
    except Exception:
        raise AconsoleError(
            ErrorCode.POLICY_UNSUPPORTED, ErrorCategory.INFRA, "Settings keyring is unavailable"
        ) from None
    if not key or "\x00" in key:
        raise AconsoleError(
            ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, "Settings key is missing or invalid"
        )
    return key
