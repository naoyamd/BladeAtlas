# Third-party data and software notices

## NASA Rotor 67 geometry

The Rotor 67 baseline coordinates in this repository are transcribed from:

> A. J. Strazisar, J. R. Wood, M. D. Hathaway, and K. L. Suder,
> *Laser Anemometer Measurements in a Transonic Axial-Flow Fan Rotor*,
> NASA Technical Paper 2879, 1989. Document ID 19900001929.

Source record: <https://ntrs.nasa.gov/citations/19900001929>

The NASA Technical Reports Server marks this record as `Public` and
`Work of the US Gov. Public Use Permitted.` The data are therefore kept
separate from the MIT-licensed source code and identified as
`LicenseRef-US-Government-Work-Public-Use-Permitted`. NASA should be
acknowledged as the source. No NASA insignia, logotype, seal, or other brand
asset is included. NASA has not reviewed or endorsed this software or its
generated geometries.

The tabulated Rotor 67 geometry is the design-speed ("hot") aerodynamic shape,
not the manufacturing cold shape. The repository's structural meshes idealize
the root as a hub cut and do not reproduce the original platform, attachment,
disk, fillet, material, residual stress, or cold-to-hot deformation model.

## Python dependencies

- NumPy: BSD-3-Clause. <https://numpy.org/>
- pytest (development only): MIT. <https://pytest.org/>

Gmsh is not linked, imported, or redistributed. The project only writes the
documented MSH exchange format. Users who independently run Gmsh must comply
with its own license. Commercial CAD/meshing assets are not bundled.

## Solver interoperability references

The generated ANSYS Mechanical, Abaqus, and CalculiX adapter files use public
input keywords or documented scripting API names. No solver executable,
library, documentation text, example model, logo, or other proprietary asset is
copied or redistributed. Users must obtain and license commercial solvers
independently. Solver names are used only to describe interoperability; no
vendor has reviewed or endorsed BladeAtlas.
