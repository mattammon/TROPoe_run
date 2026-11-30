# Global spectral coverage reference

On any dashboard page enable **Show spectral coverage & gas absorption** in the
sidebar. The expandable panel appears above the page and supports Ch1/Ch2,
H2O and CO2 (default), N2O, CO, CH4 and O3, zoom, PNG export and interactive HTML
download. Active group bands are shown; a local checkbox also includes disabled
group bands without changing analysis selections. New bands are read directly
from spectralBands.py. Shading represents configured continuous intervals, not
individual valid observations or historical VIP contents.

Reference data: Oxford EODG Atmospheric Infrared Spectrum Atlas,
https://eodg.atm.ox.ac.uk/ATLAS/zenith-absorption . RFM / HITRAN 2012 / US Standard
Atmosphere, not the example scripts' simplified RADIS columns, and not a
case-specific or instrument-convolved calculation.

Bundled coverage_optical_depth.csv was extracted from the named molecular series
in https://eodg.atm.ox.ac.uk/ATLAS/data_files/opt/100/{part}/{gas}.js with part=0,1,2
and gas=h2o,co2,n2o,co,ch4,o3. The published numeric pairs within 499–3001 cm^-1
were joined by wavenumber without rescaling (2,502 rows; approximately 1 cm^-1
sampling). Nonpositive values are hidden only on the logarithmic plot. Credit:
Earth Observation Data Group, Department of Physics, University of Oxford.
No network access or RADIS installation is required at runtime.
