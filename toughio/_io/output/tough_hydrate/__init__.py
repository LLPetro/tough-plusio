from ._tough_hydrate import (
    inspect_out,
    read_element,
    read_out,
    read_out_all,
    read_save,
)
from .._helpers import register


register("tough+hydrate-element", [], read_element)
register("tough+hydrate-save", [], read_save)
register("tough+hydrate-out", [], read_out)
