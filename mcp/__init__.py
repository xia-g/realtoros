"""Project MCP server package, merged with the installed MCP SDK.

The project's own MCP server lives under the ``mcp`` name, which shadows the
pip-distributed SDK of the same name. The package path is extended with the SDK
location and the SDK's public exports are re-applied here, so both the project
modules and the SDK API (``mcp.server.lowlevel``, ``mcp.types``, ...) resolve.
"""

import os
import sysconfig

_sdk_root = os.path.join(sysconfig.get_paths().get("purelib", ""), "mcp")
if os.path.isdir(_sdk_root) and _sdk_root not in __path__:
    __path__.append(_sdk_root)

_sdk_init = os.path.join(_sdk_root, "__init__.py")
if os.path.isfile(_sdk_init):
    with open(_sdk_init, "rb") as _fh:
        exec(compile(_fh.read(), _sdk_init, "exec"), globals())
