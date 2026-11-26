# Stub for compliance commands to prevent ModuleNotFoundError
class StubCommand:
    pass

# Добавляем динамически все, что могут пытаться импортировать, чтобы избежать AttributeError
import sys
import types
module = sys.modules[__name__]
for name in ['CreateOrganizationCommand', 'UpdateOrganizationCommand', 'DeleteOrganizationCommand', 'ArchiveOrganizationCommand']:
    setattr(module, name, StubCommand)
