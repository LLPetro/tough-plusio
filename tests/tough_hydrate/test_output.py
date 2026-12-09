import io

import numpy as np
import pytest

import toughio
from toughio._io.output.tough_hydrate import read_out
from toughio.hydrate import inspect_out, read_out_all


OUT = """
                                                           Output data after (       2,    7)-2-time steps
                    TOTAL TIME (s)
                     3.0000E+00
   ELEM  INDEX     P           T        S_Hydrate   S_Aqueous
                   (Pa)       (dC)
   A00 0     1  2.7000E+06  1.0000E+00  0.0000E+00  1.0000E+00
   A00 1*    2  5.8473-100  4.5788E-01  6.1867E+00  9.0000E-01

   ELEM1    ELEM2   INDEX  Heat Flow    Gas Flow   Aqu. Flow
                              (W)        (Kg/s)      (Kg/s)
   A00 0    A00 1       1  1.9928E+04  5.9195E-03  6.7948E-01
"""

OUT_SEVEN_COLS = """
    Output data after (       1,    4)-2-time steps
                    TOTAL TIME (s)
                     1.0000E+01
   ELEM   INDEX    Pressure     Temperature  S_Hydrate
                     (Pa)        (Deg. C)
   A00 0      1  1.0000000E+07  1.00000E+01  5.0000E-01
   A00 1      2  9.9000000E+06  9.90000E+00  4.0000E-01
   A00 2*     3  9.8000000E+06  9.80000E+00  0.0000E+00

   ELEM1    ELEM2   INDEX  Heat Flow    Gas Flow   Aqu. Flow  CH4inGs-Flo CH4inAq-Flo   Gas Veloc   Aqu Veloc
                              (W)        (Kg/s)      (Kg/s)      (Kg/s)      (Kg/s)      (m/s)       (m/s)
________________________________________________________________________________________________________________

   A00 0    A00 1       1  7.5157E+02  1.2472E-02  3.7479E-02  1.2470E-02  6.6797E-05  6.7766E-04  3.5441E-05
   A00 1    A00 2       2 -1.2500E+02 -2.5000E-03 -4.5000E-02 -2.4900E-03 -1.2000E-05 -3.1000E-04 -2.2000E-05

    Output data after (       2,    8)-2-time steps
                    TOTAL TIME (s)
                     2.0000E+01
   ELEM   INDEX    Pressure     Temperature  S_Hydrate
                     (Pa)        (Deg. C)
   A00 0      1  9.5000000E+06  9.50000E+00  4.5000E-01
   A00 1      2  9.4000000E+06  9.40000E+00  3.5000E-01
   A00 2*     3  9.3000000E+06  9.30000E+00  0.0000E+00

   ELEM1    ELEM2   INDEX  Heat Flow    Gas Flow   Aqu. Flow  CH4inGs-Flo CH4inAq-Flo   Gas Veloc   Aqu Veloc
                              (W)        (Kg/s)      (Kg/s)      (Kg/s)      (Kg/s)      (m/s)       (m/s)
________________________________________________________________________________________________________________

   A00 0    A00 1       1  8.5000E+02  2.2000E-02  4.1000E-02  2.1900E-02  7.1000E-05  7.2000E-04  4.1000E-05
   A00 1    A00 2       2 -2.5000E+02 -3.5000E-03 -5.5000E-02 -3.4900E-03 -2.2000E-05 -4.1000E-04 -3.2000E-05
"""


@pytest.mark.parametrize("file_type", ["element", "connection"])
def test_out(file_type):
    output = toughio.read_output(
        io.StringIO(OUT),
        file_format="tough+hydrate-out",
        connection=file_type == "connection",
    )
    output = output[0]
    assert output.time == 3.0

    if file_type == "element":
        assert list(output.labels) == ["A00 0", "A00 1"]
        assert output.data["P"][1] == 5.8473e-100
    else:
        assert [list(x) for x in output.labels] == [["A00 0", "A00 1"]]
        assert output.data["Aqu. Flow"][0] == 0.67948


def test_out_connection_single_space_adjacent_headers():
    """Single-space gap between CH4inGs-Flo and CH4inAq-Flo must not shift columns."""
    conns = toughio.read_output(
        io.StringIO(OUT_SEVEN_COLS),
        file_format="tough+hydrate-out",
        connection=True,
    )
    assert len(conns) == 2
    c0 = conns[0]
    assert c0.time == 10.0
    assert list(c0.data) == [
        "Heat Flow",
        "Gas Flow",
        "Aqu. Flow",
        "CH4inGs-Flo",
        "CH4inAq-Flo",
        "Gas Veloc",
        "Aqu Veloc",
    ]
    assert [list(x) for x in c0.labels] == [["A00 0", "A00 1"], ["A00 1", "A00 2"]]
    np.testing.assert_allclose(c0.data["Heat Flow"], [751.57, -125.0])
    np.testing.assert_allclose(c0.data["Gas Flow"], [1.2472e-2, -2.5e-3])
    np.testing.assert_allclose(c0.data["Aqu. Flow"], [3.7479e-2, -4.5e-2])
    np.testing.assert_allclose(c0.data["CH4inGs-Flo"], [1.2470e-2, -2.49e-3])
    np.testing.assert_allclose(c0.data["CH4inAq-Flo"], [6.6797e-5, -1.2e-5])
    np.testing.assert_allclose(c0.data["Gas Veloc"], [6.7766e-4, -3.1e-4])
    np.testing.assert_allclose(c0.data["Aqu Veloc"], [3.5441e-5, -2.2e-5])


def test_out_arbitrary_dynamic_headers():
    """Column names are inferred dynamically without any hardcoded variable list."""
    text = """
    Output data after (1, 1)-time steps
                    TOTAL TIME (s)
                     5.0000E+00
   ELEM1    ELEM2   INDEX Total Mass Flux CO2inGs-Flo CO2inAq-Flo  Inhib. Flow   Custom Vel
                               (kg/s)        (kg/s)      (kg/s)       (kg/s)        (m/s)
____________________________________________________________________________________________

   A00 0    A00 1       1     1.1000E+01   2.2000E+00  3.3000E-01   4.4000E-02   5.5000E-03
   A00 1    A00 2       2    -6.6000E+00  -7.7000E-01 -8.8000E-02  -9.9000E-03  -1.2000E-03
"""
    info = inspect_out(io.StringIO(text))
    assert info["connection_variables"] == [
        "Total Mass Flux",
        "CO2inGs-Flo",
        "CO2inAq-Flo",
        "Inhib. Flow",
        "Custom Vel",
    ]
    assert info["connection_units"] == {
        "Total Mass Flux": "kg/s",
        "CO2inGs-Flo": "kg/s",
        "CO2inAq-Flo": "kg/s",
        "Inhib. Flow": "kg/s",
        "Custom Vel": "m/s",
    }

    conn = toughio.read_output(
        io.StringIO(text),
        file_format="tough+hydrate-out",
        connection=True,
        time_steps=0,
    )
    assert list(conn.data) == info["connection_variables"]
    np.testing.assert_allclose(conn.data["Total Mass Flux"], [11.0, -6.6])
    np.testing.assert_allclose(conn.data["CO2inGs-Flo"], [2.2, -0.77])
    np.testing.assert_allclose(conn.data["CO2inAq-Flo"], [0.33, -0.088])
    np.testing.assert_allclose(conn.data["Inhib. Flow"], [0.044, -0.0099])
    np.testing.assert_allclose(conn.data["Custom Vel"], [0.0055, -0.0012])


def test_out_unaligned_and_touching_headers():
    """Unaligned synthetic headers and zero-space touching headers parse cleanly."""
    unaligned = """
    Output data after (1, 1)
    TOTAL TIME (s)
    1.0
   ELEM1    ELEM2   INDEX  Heat Flow   Gas Flow   Aqu. Flow
   A00 0    A00 1       1  1.0 2.0 3.0
"""
    c1 = toughio.read_output(
        io.StringIO(unaligned),
        file_format="tough+hydrate-out",
        connection=True,
        time_steps=0,
    )
    assert list(c1.data) == ["Heat Flow", "Gas Flow", "Aqu. Flow"]
    np.testing.assert_allclose(
        [c1.data["Heat Flow"][0], c1.data["Gas Flow"][0], c1.data["Aqu. Flow"][0]],
        [1.0, 2.0, 3.0],
    )

    touching = """
    Output data after (1, 1)
    TOTAL TIME (s)
    2.0
   ELEM1    ELEM2   INDEX  AlphaBetaColGammaDelta
   A00 0    A00 1       1  1.2345E+01  6.7890E+01
"""
    c2 = toughio.read_output(
        io.StringIO(touching),
        file_format="tough+hydrate-out",
        connection=True,
        time_steps=0,
    )
    assert len(c2.data) == 2
    vals = [c2.data[k][0] for k in c2.data]
    np.testing.assert_allclose(vals, [12.345, 67.89])


def test_out_eight_char_labels_and_leading_blanks():
    """8-char labels preserve leading blanks in element and connection tables."""
    text = """
    Output data after (1, 2)
    TOTAL TIME (s)
    4.0
   ELEM   INDEX    Pressure     Temperature
                     (Pa)        (Deg. C)
__________________________________________________

C0001X01      1  1.0500000E+07  2.00000E+01
C0002X02      2  1.0250000E+07  2.00000E+01
   BND01*     3  1.0000000E+07  2.00000E+01

   ELEM1    ELEM2   INDEX  Heat Flow    Gas Flow   Aqu. Flow  CH4inGs-Flo CH4inAq-Flo   Gas Veloc   Aqu Veloc
                              (W)        (Kg/s)      (Kg/s)      (Kg/s)      (Kg/s)      (m/s)       (m/s)
________________________________________________________________________________________________________________

C0001X01 C0002X02       1 -9.4453E+02  0.0000E+00 -1.0003E-02  0.0000E+00 -1.7248E-89  0.0000E+00 -3.3228E-05
C0002X02    BND01       2 -9.7114E+02  0.0000E+00 -1.0382E-02  0.0000E+00 -8.1461E-88  0.0000E+00 -3.4509E-05
   BND01 C0001X01       3  1.0000E+02  0.0000E+00  1.0000E-03  0.0000E+00  0.0000E+00  0.0000E+00  3.0000E-06
"""
    bundle = read_out_all(io.StringIO(text))
    elem = bundle["elements"][0]
    conn = bundle["connections"][0]

    assert list(elem.labels) == ["C0001X01", "C0002X02", "   BND01"]
    assert [list(x) for x in conn.labels] == [
        ["C0001X01", "C0002X02"],
        ["C0002X02", "   BND01"],
        ["   BND01", "C0001X01"],
    ]
    np.testing.assert_allclose(conn.data["Aqu Veloc"], [-3.3228e-5, -3.4509e-5, 3.0e-6])

    # Verify ConnectionOutput.to_element matches 8-char labels directly.
    mesh = {
        "elements": {
            "C0001X01": {"center": [0.0, 0.0, 0.0]},
            "C0002X02": {"center": [1.0, 0.0, 0.0]},
            "   BND01": {"center": [2.0, 0.0, 0.0]},
        },
        "connections": {
            "C0001X01C0002X02": {"interface_area": 1.0},
            "C0002X02   BND01": {"interface_area": 1.0},
            "   BND01C0001X01": {"interface_area": 1.0},
        },
    }
    projected = conn.to_element(mesh, linear_data=("Gas Veloc", "Aqu Veloc"))
    assert projected.data["Aqu Veloc"].shape == (3, 3)
    assert np.all(np.isfinite(projected.data["Aqu Veloc"]))


def test_out_labels_with_spaces_and_right_shifted_index():
    """Labels ending in digits after spaces must not be mistaken for INDEX."""
    text = """
    Output data after (1, 1)
    TOTAL TIME (s)
    1.0
   ELEM   INDEX    Pressure     Temperature
                     (Pa)        (Deg. C)
__________________________________________________

ELEM   1       1  1.0000000E+07  2.10000E+01
ELEM   2       2  1.0000000E+07  2.20000E+01
   BND01*      3  1.0000000E+07  2.30000E+01
"""
    elem = toughio.read_output(
        io.StringIO(text), file_format="tough+hydrate-out", time_steps=0
    )
    assert list(elem.labels) == ["ELEM   1", "ELEM   2", "   BND01"]
    np.testing.assert_allclose(elem.data["Temperature"], [21.0, 22.0, 23.0])


def test_out_explicit_label_length_for_all_blank_prefixed_names():
    """Explicit label_length=8 preserves leading blanks even when all rows are blank-prefixed."""
    text = """
    Output data after (1, 1)
    TOTAL TIME (s)
    1.0
   ELEM   INDEX    Pressure
   BND01      1  1.0000E+07
   BND02*     2  1.0000E+07

   ELEM1    ELEM2   INDEX  Heat Flow    Aqu Veloc
   BND01    BND02       1  1.0000E+02  2.0000E-05
"""
    e_auto = read_out(io.StringIO(text), file_type="element", time_steps=0)
    e_len8 = read_out(
        io.StringIO(text), file_type="element", time_steps=0, label_length=8
    )
    c_auto = read_out(io.StringIO(text), file_type="connection", time_steps=0)
    c_len8 = read_out(
        io.StringIO(text), file_type="connection", time_steps=0, label_length=8
    )
    assert list(e_auto.labels) == ["BND01", "BND02"]
    assert list(e_len8.labels) == ["   BND01", "   BND02"]
    assert [list(x) for x in c_auto.labels] == [["BND01", "BND02"]]
    assert [list(x) for x in c_len8.labels] == [["   BND01", "   BND02"]]

    with pytest.raises(ValueError, match="label_length"):
        read_out(io.StringIO(text), label_length=6)


def test_out_large_indices_and_fortran_numeric_quirks():
    """Indices >= 100000, glued negatives, D/E-less exponents, and **** overflows."""
    text = """
    Output data after (1, 1)
    TOTAL TIME (s)
    1.25D+02
   ELEM   INDEX    Pressure     Temperature  S_Hydrate   PC_w
   A2H83*100000  1.1810E+07-2.5000E+01  5.8473-100  ***********
   A2H84 100001  1.2345-12.345          1.25D-03    NaN

   ELEM1    ELEM2   INDEX  Heat Flow    Gas Flow   Aqu. Flow
   A1D48    A1D49 1000000 -2.2703E+04-1.2345E-03  ***********
   A1D49*   A1D50*1000001  5.8473-100-1.5000+102  2.5000D-04
"""
    bundle = read_out_all(io.StringIO(text))
    elem = bundle["elements"][0]
    conn = bundle["connections"][0]

    assert elem.time == 125.0
    assert list(elem.labels) == ["A2H83", "A2H84"]
    np.testing.assert_allclose(elem.data["Pressure"], [1.181e7, 1.2345])
    np.testing.assert_allclose(elem.data["Temperature"], [-25.0, -12.345])
    np.testing.assert_allclose(elem.data["S_Hydrate"], [5.8473e-100, 1.25e-3])
    assert np.all(np.isnan(elem.data["PC_w"]))

    assert [list(x) for x in conn.labels] == [["A1D48", "A1D49"], ["A1D49", "A1D50"]]
    np.testing.assert_allclose(conn.data["Heat Flow"], [-2.2703e4, 5.8473e-100])
    np.testing.assert_allclose(conn.data["Gas Flow"], [-1.2345e-3, -1.5e102])
    assert np.isnan(conn.data["Aqu. Flow"][0])
    assert conn.data["Aqu. Flow"][1] == pytest.approx(2.5e-4)


def test_out_merges_multiple_and_diffusive_connection_tables():
    """Multiple connection tables and diffusive flow tables merge cleanly."""
    text = """
    Output data after (1, 2)
    TOTAL TIME (s)
    6.250000E-02
   ELEM1    ELEM2   INDEX  Heat Flow    Aqu Veloc
                              (W)         (m/s)
______________________________________________________

C0001X01 C0002X02       1  4.6085E+04  8.9619E-03
C0002X02    BND01       2  1.8979E+03  3.6789E-04

   ELEM1    ELEM2   INDEX  Extra Flux
                             (kg/s)
______________________________________________________

C0002X02    BND01       2  2.0000E-05
C0001X01 C0002X02       1  1.0000E-05

 MASS FLOW RATES (kg/s) FROM DIFFUSION

 ELEM1 ELEM2    PHASE COM    PHASE COM    PHASE COM    PHASE COM
                -1-  -1-     -1-  -2-     -2-  -1-     -2-  -2-
 C0001 C0002   1.00000E-10  2.00000E-10 -6.33280E-10  0.00000E+00
 C0002    BN   0.00000E+00  3.00000E-11 -3.82446E-13  4.00000E-12
 ********************************************************************
"""
    info = inspect_out(io.StringIO(text))
    assert info["connection_variables"] == [
        "Heat Flow",
        "Aqu Veloc",
        "Extra Flux",
        "Diff_P1_C1",
        "Diff_P1_C2",
        "Diff_P2_C1",
        "Diff_P2_C2",
    ]
    assert info["connection_units"]["Extra Flux"] == "kg/s"
    assert info["connection_units"]["Diff_P2_C1"] == "kg/s"

    conn = toughio.read_output(
        io.StringIO(text),
        file_format="tough+hydrate-out",
        connection=True,
        time_steps=0,
    )
    assert [list(x) for x in conn.labels] == [
        ["C0001X01", "C0002X02"],
        ["C0002X02", "   BND01"],
    ]
    # Reordered second table is aligned to the first table's connection order.
    np.testing.assert_allclose(conn.data["Extra Flux"], [1.0e-5, 2.0e-5])
    np.testing.assert_allclose(conn.data["Diff_P2_C1"], [-6.3328e-10, -3.82446e-13])
    np.testing.assert_allclose(conn.data["Diff_P2_C2"], [0.0, 4.0e-12])


def test_out_labels_order_and_time_steps():
    """labels_order and time_steps work for both element and connection outputs."""
    e_reordered = toughio.read_output(
        io.StringIO(OUT_SEVEN_COLS),
        file_format="tough+hydrate-out",
        labels_order=["A00 2", "A00 0"],
        time_steps=-1,
    )
    assert e_reordered.time == 20.0
    assert list(e_reordered.labels) == ["A00 2", "A00 0"]
    np.testing.assert_allclose(e_reordered.data["Pressure"], [9.3e6, 9.5e6])

    c_reordered = toughio.read_output(
        io.StringIO(OUT_SEVEN_COLS),
        file_format="tough+hydrate-out",
        connection=True,
        labels_order=[["A00 1", "A00 2"], ["A00 0", "A00 1"]],
        time_steps=[1, 0],
    )
    assert [c.time for c in c_reordered] == [20.0, 10.0]
    assert [list(x) for x in c_reordered[0].labels] == [
        ["A00 1", "A00 2"],
        ["A00 0", "A00 1"],
    ]
    np.testing.assert_allclose(c_reordered[0].data["Aqu Veloc"], [-3.2e-5, 4.1e-5])
    np.testing.assert_allclose(c_reordered[1].data["Aqu Veloc"], [-2.2e-5, 3.5441e-5])


def test_inspect_out_and_read_out_all_without_connections(tmp_path):
    """Element-only outputs report has_connections=False and read cleanly."""
    text = """
    Output data after (1, 2)
    TOTAL TIME (s)
    1.0000E+02
   ELEM   INDEX    Pressure     Temperature  S_Hydrate
                     (Pa)        (Deg. C)
   A00 0      1  1.0000000E+07  1.00000E+01  5.0000E-01
   A00 1      2  9.9000000E+06  9.90000E+00  4.0000E-01

    Output data after (2, 4)
    TOTAL TIME (s)
    2.0000E+02
   ELEM   INDEX    Pressure     Temperature  S_Hydrate
                     (Pa)        (Deg. C)
   A00 0      1  9.8000000E+06  9.80000E+00  3.0000E-01
   A00 1      2  9.7000000E+06  9.70000E+00  2.0000E-01
"""
    path = tmp_path / "run.out"
    path.write_text(text, encoding="latin-1")

    info = inspect_out(path)
    assert info == {
        "n_steps": 2,
        "times": [100.0, 200.0],
        "has_elements": True,
        "has_connections": False,
        "element_variables": ["Pressure", "Temperature", "S_Hydrate"],
        "element_units": {"Pressure": "Pa", "Temperature": "Deg. C"},
        "connection_variables": [],
        "connection_units": {},
        "n_elements": 2,
        "n_connections": 0,
    }

    assert (
        toughio.read_output(path, file_format="tough+hydrate-out", connection=True)
        == []
    )
    with pytest.raises(IndexError):
        toughio.read_output(
            path, file_format="tough+hydrate-out", connection=True, time_steps=-1
        )

    last_bundle = read_out_all(path, time_steps=-1)
    assert last_bundle["elements"].time == 200.0
    assert last_bundle["connections"] is None
    assert last_bundle["element_units"] == {"Pressure": "Pa", "Temperature": "Deg. C"}
    assert last_bundle["connection_units"] == {}


def test_inspect_out_late_connection_table_and_empty_file():
    """Connection tables appearing only after the first step are still detected."""
    text = """
    Output data after (1, 1)
    TOTAL TIME (s)
    1.0
   ELEM   INDEX    Pressure
   A00 0      1  1.0000E+07
   A00 1      2  9.0000E+06

    Output data after (2, 2)
    TOTAL TIME (s)
    2.0
   ELEM   INDEX    Pressure
   A00 0      1  9.5000E+06
   A00 1      2  8.5000E+06

   ELEM1    ELEM2   INDEX  Heat Flow    Aqu Veloc
                              (W)         (m/s)
   A00 0    A00 1       1  1.0000E+02  2.0000E-05
"""
    info = inspect_out(io.StringIO(text))
    assert info["n_steps"] == 2
    assert info["times"] == [1.0, 2.0]
    assert info["has_elements"] and info["has_connections"]
    assert info["connection_variables"] == ["Heat Flow", "Aqu Veloc"]
    assert info["connection_units"] == {"Heat Flow": "W", "Aqu Veloc": "m/s"}
    assert info["n_connections"] == 1

    empty = inspect_out(io.StringIO("header without print-outs\n"))
    assert empty["n_steps"] == 0
    assert not empty["has_elements"] and not empty["has_connections"]


def test_table():
    text = "Subdomain MON1\nTime [days]   Pressure(Pa)  Saturation\n 1.0  2.0e6  0.5\n Time [days] Pressure(Pa) Saturation\n 2.0  2.1e6  0.4\n"
    history = toughio.read_table(io.StringIO(text), file_format="tough+hydrate")
    assert isinstance(history, toughio.HistoryOutput)
    assert list(history) == ["Time", "Pressure", "Saturation"]
    assert history.units["Time"] == "d"
    np.testing.assert_allclose(history["Pressure (Pa)"], [2.0e6, 2.1e6])
    assert {k: history.metadata[k] for k in ("title", "type", "label")} == {
        "title": "Subdomain MON1",
        "type": "rock",
        "label": "MON1",
    }


@pytest.mark.hydrate_outputs
@pytest.mark.parametrize("case", ["Test_1P", "Test_2Qp", "Test_3T", "Test_VB"])
def test_solver_outputs(outputs, case):
    root = outputs / case
    out_file = root / f"{case}.out"
    info = inspect_out(out_file)
    assert info["has_elements"] and info["has_connections"]
    assert info["connection_variables"] == [
        "Heat Flow",
        "Gas Flow",
        "Aqu. Flow",
        "CH4inGs-Flo",
        "CH4inAq-Flo",
        "Gas Veloc",
        "Aqu Veloc",
    ]

    elements = toughio.read_output(out_file, file_format="tough+hydrate-out")
    connections = toughio.read_output(
        out_file, file_format="tough+hydrate-out", connection=True
    )
    assert elements and connections and len(elements) == len(connections)
    assert all(np.shape(c.labels)[1] == 2 for c in connections)
    assert all(list(c.data) == info["connection_variables"] for c in connections)

    save = toughio.read_output(root / "SAVE", file_format="tough+hydrate-save")
    assert len(save.labels) == len(elements[-1].labels)

    plot = toughio.read_output(
        root / "Plot_Data_Elem", file_format="tough+hydrate-element"
    )
    assert plot and plot[0].data

    for path in root.iterdir():
        if path.name.endswith("Time_Series") or path.name == "Hydrate_Status":
            history = toughio.read_table(path, file_format="tough+hydrate")
            assert history.metadata["title"] or path.name == "Hydrate_Status"
            assert all(np.ndim(v) == 1 for v in history.values())
