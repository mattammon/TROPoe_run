import numpy as np
import pandas as pd
import os
from config import *
from spectralBands import *
import secrets

class VIP:
    def __init__(self,sfc_block=True,irs_type=1,recenter=1,
                 mwr_type=0,cbh_type=1,add_tropoe=0,
                 model_block=False,default_pres=980.0,default_cbh=2.0,
                 output_akernal=1,clobber=0,isolated_work=False,output_dir=None):

        self.vip_id = secrets.token_hex(16)
        self.lbl_temp_dir = f'{DATA_DIR}/tmp2'
        if isolated_work:
            self.lbl_temp_dir = f'{self.lbl_temp_dir}/worker_{self.vip_id}'
            os.makedirs(self.lbl_temp_dir, exist_ok=False)
        self.sfc_block = sfc_block
        self.irs_type = irs_type
        self.recenter = recenter
        self.mwr_type = mwr_type
        self.cbh_type = cbh_type
        self.add_tropoe = add_tropoe
        self.model_block = model_block
        self.default_pres = default_pres
        self.default_cbh = default_cbh
        self.clobber = clobber
        if output_akernal not in (0, 1, 2):
            raise ValueError('output_akernal must be 0, 1, or 2')
        self.output_akernal = output_akernal

        self.output_dir = str(output_dir or SHARED_RETRIEVAL_OUTPUT_DIR)
        os.makedirs(self.output_dir, exist_ok=True)
        self.vip_file = f'{VIP_DIR}/curr_VIP_{self.vip_id}.txt'

        self.site_lon, self.site_lat = site_coordinates[SITE]
        self.site_alt = site_altitude[SITE]

        self.min_noise_wnum = '500,522,546,575,600,631,747,1439,1770,1790,1884,2217,3000'
        self.min_noise_spec = '65.309,14.056,3.283,1.333,0.813,0.557,0.304,0.581,0.822,0.035,0.025,0.023,0.044'

    def vip_config(self,irs_channel=None,band=None):
        try:
            os.remove(self.vip_file)
        except FileNotFoundError:
            pass
        if irs_channel == 1:
            band_label = ''
            band_label2 = ''
            spectral_bands = ch1_bands
        elif irs_channel == 2:
            band_label = f'_B{band}'
            band_label2 = f'band{band}'
            spectral_bands = ch2_bands[band_label2]

        vip_kwargs = {
            'irs_channel':irs_channel,
            'band':band,
            'band_label':band_label,
            'band_label2':band_label2,
            'spectral_bands':spectral_bands,
        }

        return vip_kwargs


    def write_vip(self,irs_channel=None,band=None):
        file = self.vip_file
        vip_kwargs = self.vip_config(irs_channel=irs_channel,band=band)

        with open(file, 'w') as f:
            f.write('tres = 10     # Temporal resolution [min], 0 implies maximum (native) temporal resolution\n')
            f.write('avg_instant = 1\n')
            f.write('\n')
            f.write(f'station_lat = {self.site_lat}         # Station latitude [degN]\n')
            f.write(f'station_lon = {self.site_lon}      # Station longitude [degE]\n')
            f.write(f'station_alt = {self.site_alt}         # Station altitude [m MSL]\n')
            f.write(f'station_pres = {self.default_pres}        # Station pressure [mb]; will be only be used if there is no other Psfc input\n')
            f.write('\n')
            f.write(f'irs_type = {self.irs_type}                    # Specifies the type of IRS data to read\n')
            f.write(f'irsch1_path = {DATA_DIR}/irs_ch{irs_channel}/{SITE}/{MASTER_DATA_FOLDER}     # Path to the IRS ch1 radiance files\n')
            f.write(f'irssum_path = {SUM_DIR}/{MASTER_DATA_FOLDER}     # Path to the IRS summary files\n')
            f.write(f'irseng_path = {ENG_DIR}/{MASTER_DATA_FOLDER}     # Path to the IRS engineering files\n')
            f.write('irs_use_missingDataFlag = 0\n')
            f.write('irs_min_noise_flag = 1\n')
            f.write(f'irs_min_noise_wnum = {self.min_noise_wnum}     # Wavenumber array [cm-1] for the minimum noise spectrum\n')
            f.write(f'irs_min_noise_spec = {self.min_noise_spec}     # Noise array [RU] for the minimum noise spectrum\n')
            #f.write('irs_noise_inflation = 1.5\n')
            f.write('\n')
            f.write(f'cbh_type = {self.cbh_type}                # Specifies the type of CBH data to read\n')
            f.write(f'cbh_path = {DATA_DIR}/dlfp       # Path to the CBH data\n')
            f.write(f'cbh_default_ht = {self.default_cbh}        # Default CBH height [km AGL], if no CBH data found\n')
            f.write('\n')
            if self.sfc_block is True:
                f.write('ext_sfc_temp_type = 1\n')
                f.write('ext_sfc_temp_fieldname = temp_mean\n')
                f.write('ext_sfc_temp_units = 1\n')
                f.write('ext_sfc_temp_npts = 1\n')
                f.write('ext_sfc_temp_random_error = 0.5\n')
                f.write('ext_sfc_temp_rep_error = 0.0\n')
                f.write('ext_sfc_wv_type = 1\n')
                f.write('ext_sfc_wv_fieldname = rh_mean\n')
                f.write('ext_sfc_wv_units = 1\n')
                f.write('ext_sfc_wv_npts = 1\n')
                f.write('ext_sfc_rh_random_error = 3.0\n')
                f.write('ext_sfc_wv_mult_error = 1.0\n')
                f.write('ext_sfc_wv_rep_error = 0.0\n')
                f.write('ext_sfc_pres_type = 1\n')
                f.write('ext_sfc_pres_fieldname = atmos_pressure\n')
                f.write('ext_sfc_pres_units = 1\n')
                f.write(f'ext_sfc_path = {SFC_DIR}/{MASTER_DATA_FOLDER}\n')
                f.write('ext_sfc_rootname = sgpmetE13\n')
                f.write('ext_sfc_time_format = 0\n')
                f.write('ext_sfc_time_delta = 0.2\n')
                f.write('ext_sfc_relative_height = 0\n')
                f.write('\n')
            f.write(f'output_rootname = tropoeOutput_Ch{irs_channel}{vip_kwargs["band_label"]}      # String with the rootname of the output file\n')
            f.write(f'output_path = {self.output_dir}          # Path where the output file will be placed\n')
            f.write(f'output_clobber = {self.clobber}\n')
            f.write(f'output_akernal = {self.output_akernal} # Save averaging kernel for information-content analysis\n')
            f.write('\n')
            f.write(f'spectral_bands = {vip_kwargs["spectral_bands"]} #{vip_kwargs["band_label2"]}\n')
            f.write('\n')
            f.write('lbl_tape3 = TAPE3.10-3500cm-1.first_7_molecules\n')
            f.write(f'lbl_temp_dir = {self.lbl_temp_dir}\n')
            f.write('\n')
            f.write(f'recenter_prior = {self.recenter}\n')

            f.write('retrieve_lcloud = 0\n')

            f.write(f'max_iterations = 9\n')
            f.close()



