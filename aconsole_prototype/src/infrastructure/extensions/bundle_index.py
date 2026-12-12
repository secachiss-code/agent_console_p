"""Index of the extension archives shipped with AConsole."""

import msgspec

from contracts.extension_dto import CatalogIndex


class BundleIndex(msgspec.Struct, frozen=True, kw_only=True):
    catalog: CatalogIndex
    sha256: dict[str, str]
