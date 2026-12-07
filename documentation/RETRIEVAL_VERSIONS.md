# Comparing retrieval versions

Keep the output from each Jacobian or gamma configuration in its own folder. You can use folders with identical TROPoe output filenames; the dashboard matches each folder independently and uses the NetCDF record times. Keep archives beside the active retrieval root if possible so the ordinary catalog does not discover archived results as active results.

1. Open the desired case collection and enable the bands you want to compare.
2. Choose **Retrieval versions** from **Plot**. The active output folder is labeled **Current**.
3. Enter one folder per line, for example:

   ```text
   Original Jacobian = /data/tropoe_versions/original
   Fixed gamma = /data/tropoe_versions/fixed_gamma
   ```

   To prefill this list each time the dashboard starts, set `RETRIEVAL_VERSION_DIRS` in `config.py` to a dictionary mapping labels to paths. Use paths visible to the process running Streamlit (typically inside the container). When a listed version is inside another listed folder, this page excludes the inner folder from the outer folder's scan.

4. Select the versions, band and date range. Use **Profile case** to overlay the selected case's retrieved temperature and water-vapor profiles on its radiosonde. The match table shows which file and time offset were used. If new files are added, select **Refresh version folders**.

The accuracy summary and vertical RMSE curves use a common set of cases for each variable: the radiosonde and every selected version must cover all the selected layer bin centers with finite values. Temperature and water vapor can have different case counts. RMSE pools equally weighted cases and bin centers, with no extrapolation; ΔRMSE is relative to the chosen reference version. Optionally restrict these statistics to QC 0. The matching details and per-case RMSE are downloadable. This page does not publish retrievals or write to the active catalog or retrieval queue.
