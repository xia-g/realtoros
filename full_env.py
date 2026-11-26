import os
from backend.config import settings

print("=== All settings ===")
for key, value in settings.model_fields.items():
    print(f"{key}: {value.default if value.default is not None else 'REQUIRED'}")
