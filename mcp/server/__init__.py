"""Project MCP server modules, merged with the installed SDK's ``mcp.server``.

The project keeps its tools under ``mcp.server``; the SDK provides the transport
and low-level server pieces under the same package name, so the SDK path and its
public exports are applied here as well.
"""

import os
import sysconfig

_sdk_server = os.path.join(sysconfig.get_paths().get("purelib", ""), "mcp", "server")
if os.path.isdir(_sdk_server) and _sdk_server not in __path__:
    __path__.append(_sdk_server)

_sdk_init = os.path.join(_sdk_server, "__init__.py")
if os.path.isfile(_sdk_init):
    with open(_sdk_init, "rb") as _fh:
        exec(compile(_fh.read(), _sdk_init, "exec"), globals())
