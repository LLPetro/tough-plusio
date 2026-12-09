"""
Optional TOUGH+HYDRATE helpers.

These functions are not used by :func:`toughio.read_input` and
:func:`toughio.write_input` (``file_format="tough+hydrate"``), which only parse and
write files. :class:`FieldError` is what the writer raises for a value that a record
cannot hold.
"""

from .mesh import mesh_parameters, set_activity
from .validate import validate
from .._io.input.tough_hydrate._helpers import FieldError
from .._io.output.tough_hydrate import inspect_out, read_out_all


__all__ = [
    "FieldError",
    "inspect_out",
    "mesh_parameters",
    "read_out_all",
    "set_activity",
    "validate",
]
