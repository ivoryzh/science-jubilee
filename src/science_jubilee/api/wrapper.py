import inspect
import re
from enum import Enum
from functools import wraps
from typing import List, Union

from science_jubilee.api import _runtime_enums
from science_jubilee.Machine import Machine
from science_jubilee.tools.Tool import Tool

def _sanitize_enum_name(name: str) -> str:
    # Remove invalid characters for Python identifiers
    sanitized = re.sub(r'[^a-zA-Z0-9_]', '_', name)
    # Ensure it doesn't start with a number
    if sanitized and sanitized[0].isdigit():
        sanitized = '_' + sanitized
    return sanitized if sanitized else "UNKNOWN"

def _make_resource_name_enum(name: str, resources: list) -> type:
    if not resources:
        return Enum(name, {"none": "(none)"})
    
    members = {}
    for r in resources:
        if hasattr(r, 'name'):
            member_name = _sanitize_enum_name(r.name)
            members[member_name] = r.name
        else:
            member_name = _sanitize_enum_name(str(r))
            members[member_name] = str(r)
            
    return Enum(name, members)


def _resolve_name(value) -> str:
    if isinstance(value, Enum):
        val = value.value
        if hasattr(val, 'name'):
            return val.name
        return str(val)
    if hasattr(value, 'name'):
        return value.name
    return str(value)


def wrap_machine(machine: Machine, tools: List[Tool] = None):
    """
    Creates an introspection-compatible wrapper for the Jubilee Machine.
    It generates a ToolResource enum dynamically from the list of provided tools,
    and a WellPosition enum dynamically from the labware on the machine deck.
    
    Usage in user script:
        from science_jubilee.api.wrapper import wrap_machine
        
        machine = Machine(...)
        machine.load_deck("deck.json")
        machine.deck.load_labware("plate.json", 0)
        
        syringe = HTTPSyringe(...)
        
        wrapped_machine = wrap_machine(machine, tools=[syringe])
        
        # External APIs will introspect `wrapped_machine` and automatically show
        # a dropdown of tools for `load_tool` and `pickup_tool`.
        
        # To get drop-downs for well positions in your tools:
        wrapped_syringe = wrap_tool(syringe)
        
        # External APIs introspect `wrapped_syringe` and show a drop-down 
        # of "plate:A1" for `wrapped_syringe.aspirate(location=...)`!
    """
    if tools is None:
        tools = []
        
    # 1. Build ToolResource
    tool_names = [t.name for t in tools]
    ToolResourceEnum = _make_resource_name_enum("ToolResource", tools)
    _runtime_enums.register_enum("ToolResource", ToolResourceEnum)
    
    tool_map = {t.name: t for t in tools}
    
    # 2. Build WellPosition Resource
    labware_wells = []
    labware_map = {}
    if hasattr(machine, "deck") and machine.deck is not None:
        for slot in machine.deck.slots.values():
            if getattr(slot, "has_labware", False) and getattr(slot, "labware", None) is not None:
                labware = slot.labware
                lname = labware.display_name
                labware_map[lname] = labware
                for well_name in labware.wells.keys():
                    labware_wells.append(f"{lname}:{well_name}")
                    
    WellPositionEnum = _make_resource_name_enum("WellPosition", labware_wells)
    _runtime_enums.register_enum("WellPosition", WellPositionEnum)
    
    class _MachineProxy:
        def __init__(self):
            self.machine = machine
            
        def __dir__(self):
            proxy_attrs = set(object.__dir__(self))
            machine_attrs = set(dir(self.machine))
            return sorted(list(proxy_attrs | machine_attrs))
        
        def load_tool(self, tool_name: Union[ToolResourceEnum, str]):
            """Add a new tool for use on the machine."""
            name = _resolve_name(tool_name)
            if name == "(none)":
                raise ValueError("No tools available to load.")
            if name not in tool_map:
                raise ValueError(f"Unknown tool '{name}'. Available tools: {list(tool_map.keys())}")
            
            tool = tool_map[name]
            self.machine.load_tool(tool)
            
        def pickup_tool(self, tool_name: Union[ToolResourceEnum, str]):
            """Pickup a tool that has been loaded."""
            name = _resolve_name(tool_name)
            if name == "(none)":
                raise ValueError("No tools available to pick up.")
            if name not in tool_map:
                raise ValueError(f"Unknown tool '{name}'. Available tools: {list(tool_map.keys())}")
                
            tool = tool_map[name]
            self.machine.pickup_tool(tool)
            

        def __getattr__(self, name):
            """
            Delegate any other attribute accesses to the underlying Jubilee Machine object.
            """
            return getattr(self.machine, name)

    # Attach all public methods from the underlying machine directly to the class
    # so that external class-level introspection (inspect.getmembers(type(obj))) can find them.
    for name in dir(machine):
        if name.startswith("_"):
            continue
        if hasattr(_MachineProxy, name):
            continue
            
        attr = getattr(machine, name)
        if not callable(attr):
            continue
            
        def make_machine_wrapper(method_name):
            # We must use a closure to bind the method name correctly
            def method_wrapper(self, *args, **kwargs):
                return getattr(self.machine, method_name)(*args, **kwargs)
            
            # Copy signature and docstring for external APIs
            try:
                class_attr = getattr(type(machine), method_name, None)
                sig_source = class_attr if class_attr else attr
                method_wrapper.__signature__ = inspect.signature(sig_source)
                method_wrapper.__annotations__ = getattr(attr, '__annotations__', {})
                method_wrapper.__doc__ = inspect.getdoc(attr)
                method_wrapper.__name__ = method_name
            except Exception:
                pass
            return method_wrapper
            
        setattr(_MachineProxy, name, make_machine_wrapper(name))

    return _MachineProxy()

def wrap_tool(tool: Tool):
    """
    Returns a proxy for a Tool that dynamically intercepts arguments named 
    `location` (or similar) and resolves string selections from external interfaces 
    ("labware_name:well_name") back into true Jubilee Well objects.
    """
    class _ToolProxy:
        def __init__(self):
            self._tool = tool
            
        def __dir__(self):
            return dir(self._tool)
            
        def __getattr__(self, name):
            return getattr(self._tool, name)
    
    WellPositionEnum = getattr(_runtime_enums, "WellPosition", None)
            
    for name in dir(tool):
        if name.startswith("_"):
            continue
        attr = getattr(tool, name)
        if not callable(attr):
            continue
        
        def make_wrapper(method_name, original_method):
            sig = inspect.signature(original_method)
            
            @wraps(original_method)
            def method_wrapper(self, *args, **kwargs):
                bound = sig.bind(*args, **kwargs)
                bound.apply_defaults()
                
                # Look up labwares from the tool's machine at runtime
                labware_map = {}
                machine = getattr(self._tool, "_machine", None)
                if machine and hasattr(machine, "deck") and hasattr(machine.deck, "labwares"):
                    for index, labware in machine.deck.labwares.items():
                        if labware.name is not None:
                            labware_map[labware.name] = labware
                
                # Dynamically resolve any string that looks like "labware:well"
                for k, v in bound.arguments.items():
                    if isinstance(v, str) and ":" in v:
                        lname, wname = v.split(":", 1)
                        if lname in labware_map:
                            bound.arguments[k] = labware_map[lname][wname]
                    elif isinstance(v, Enum):
                        # Also resolve Enums if they hold the location string
                        val = v.value
                        if isinstance(val, str) and ":" in val:
                            lname, wname = val.split(":", 1)
                            if lname in labware_map:
                                bound.arguments[k] = labware_map[lname][wname]
                
                return original_method(*bound.args, **bound.kwargs)
                
            # Update signature to reflect that any Well parameter can now take a string or Enum
            new_params = [inspect.Parameter('self', inspect.Parameter.POSITIONAL_OR_KEYWORD)]
            new_annotations = getattr(original_method, '__annotations__', {}).copy()
            
            for k, v in sig.parameters.items():
                if "location" in k or "well" in k or k == "blowout":
                    if WellPositionEnum:
                        new_params.append(v.replace(annotation=Union[WellPositionEnum, str]))
                        new_annotations[k] = Union[WellPositionEnum, str]
                    else:
                        new_params.append(v.replace(annotation=str))
                        new_annotations[k] = str
                else:
                    new_params.append(v)
                    
            method_wrapper.__signature__ = sig.replace(parameters=new_params)
            method_wrapper.__annotations__ = new_annotations
                
            return method_wrapper
        
        setattr(_ToolProxy, name, make_wrapper(name, attr))
            
    return _ToolProxy()
