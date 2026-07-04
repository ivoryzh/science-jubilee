"""
API Integration — runtime Enum registry
------------------------------------------
Due to Python's typing and introspection rules, dynamic Enums (like `WellPosition`)
that are created at runtime based on the Jubilee deck configuration must be stored 
in a real module in `sys.modules` for proper `pickle` and `inspect` support.

External APIs and UI introspectors resolve saved Enum types via importlib.import_module(module_name),
so they expect to find the actual class inside the module. 

This file serves as a global registry where dynamically generated Enums can be 
injected and retrieved as module attributes.
"""

ToolResource = None       # Enum: tool instance names on the machine
LabwareResource = None    # Enum: labware instance names on the deck
WellPosition = None       # Enum: labware well positions on the deck

def register_enum(name: str, enum_class) -> None:
    """Register a runtime-generated Enum into this module so external APIs can import it."""
    import sys
    setattr(sys.modules[__name__], name, enum_class)
    enum_class.__module__ = __name__
    enum_class.__qualname__ = name
