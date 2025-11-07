import streamlit as st
import pandas as pd
import os
import math
import concurrent.futures
import io
import zipfile
from types import SimpleNamespace
from datetime import date

# NOTE: heavy astronomy imports (astroquery, astropy) are imported lazily
# in helper functions below to reduce cold-start time and memory use for
# users who only open the app UI without immediately querying archives.

def _import_mast():
    from astroquery.mast import Observations
    return Observations

def _import_heasarc():
    from astroquery.heasarc import Heasarc
    return Heasarc

def _import_download_file():
    from astropy.utils.data import download_file
    return download_file

def _import_astropy_table():
    from astropy.table import Table as AstropyTable
    return AstropyTable

def _import_time():
    from astropy.time import Time
    return Time

def _import_skycoord():
    from astropy.coordinates import SkyCoord, name_resolve
    return SkyCoord, name_resolve

# =============================================================================
# Streamlit-native Functions (Adapted from archive_downloader.py)
# =============================================================================

@st.cache_data
def query_mast_st(args):
    """Query MAST using advanced criteria and return the observation table."""
    params = {}

    try:
        # --- Handle Target/Coordinates ---
        if args.target_name:
            try:
                SkyCoord, name_resolve = _import_skycoord()
                coords = SkyCoord.from_name(args.target_name)
                params['coordinates'] = coords
                # Use provided radius or a sensible default
                params['radius'] = args.radius if args.radius else '0.2 deg'
            except Exception as e:
                # Name resolution errors or other issues
                st.error(f"Could not resolve target name: '{args.target_name}': {e}")
                return None
        elif args.obs_id:
            params['obs_id'] = args.obs_id
        else:
            st.error("Please provide a Target Name or Observation ID for MAST.")
            return None
        
        # --- Handle Advanced Options ---
        if args.mission:
            params['obs_collection'] = args.mission.upper()
        if args.instrument:
            params['instrument_name'] = args.instrument.upper()
        if args.filters:
            params['filters'] = args.filters.upper()
        if args.proposal_id:
            params['proposal_id'] = args.proposal_id
            
        # --- Handle Time Range (FIXED: Check for None, not date.min/max) ---
        if args.t_min:
            Time = _import_time()
            params['t_min'] = Time(args.t_min).mjd
        if args.t_max:
            Time = _import_time()
            params['t_max'] = Time(args.t_max).mjd
            
        if 't_min' in params and 't_max' in params and params['t_max'] < params['t_min']:
            st.warning("Start Date is after End Date. Swapping them.")
            params['t_min'], params['t_max'] = params['t_max'], params['t_min']

        # Clean params: remove empty or None values
        params = {k: v for k, v in params.items() if v is not None and (not isinstance(v, str) or v.strip() != "")}

        # Sanity check: MAST requires at least one non-positional criterion
        if not params:
            st.error("Please provide at least one search criterion for MAST (e.g. Target Name, Observation ID, Mission, or Instrument).")
            return None

        # --- Execute Query ---
        with st.spinner("Querying MAST with advanced parameters..."):
            # Debug: show the actual parameters being sent to MAST
            try:
                st.debug and st.write("MAST params:", params)
            except Exception:
                # st.debug may not exist in older streamlit; ignore safely
                pass

            Observations = _import_mast()
            obs_table = Observations.query_criteria(**params)
        
        if not obs_table:
            st.warning("MAST Query returned no observations.")
            return None
        
        return obs_table
        
    except Exception as e:
        st.error(f"Failed to query MAST: {e}")
        return None

@st.cache_data
def get_mast_products_st(_obs_table):
    """Get MAST product list and return it."""
    try:
        with st.spinner(f"Fetching product list for {len(_obs_table)} observations..."):
            Observations = _import_mast()
            products = Observations.get_product_list(_obs_table)
        if not products:
            st.warning("No data products found for these observations.")
            return None
        return products
    except Exception as e:
        st.error(f"Failed to get product list from MAST: {e}")
        return None

@st.cache_data
def query_heasarc_st(args):
    """Query HEASARC with advanced criteria and return the observation table."""
    try:
        Heasarc = _import_heasarc()
        heasarc = Heasarc()
        
        # --- Handle Time Range (FIXED: Check for None, not date.min/max) ---
        time_range = None
        if args.t_min and args.t_max:
            if args.t_max < args.t_min:
                st.warning("Start Date is after End Date. Swapping them.")
                args.t_min, args.t_max = args.t_max, args.t_min
            time_range = f"{args.t_min.isoformat()}..{args.t_max.isoformat()}"
        elif args.t_min:
            time_range = f">{args.t_min.isoformat()}"
        elif args.t_max:
            time_range = f"<{args.t_max.isoformat()}"

        # --- Handle Result Max ---
        resultmax = None
        if args.resultmax and args.resultmax > 0:
            resultmax = args.resultmax

        with st.spinner("Querying HEASARC with advanced parameters..."):
            obs_table = heasarc.query_object(
                args.target_name, 
                mission=args.mission_table, 
                radius=args.radius,
                time=time_range,
                resultmax=resultmax
            )
            
        if not obs_table:
            st.warning("HEASARC Query returned no observations.")
            return None
        return obs_table
    except Exception as e:
        st.error(f"Failed to query HEASARC: {e}")
        return None

@st.cache_data
def get_heasarc_products_st(_obs_table):
    """Process HEASARC table to find downloadable products."""
    url_cols = [col for col in _obs_table.colnames if 'URL' in col.upper() and 'PUBLIC' in col.upper()]
    if not url_cols:
        url_cols = [col for col in _obs_table.colnames if 'URL' in col.upper()]
    if not url_cols:
        st.warning("No public data URL column found in HEASARC results.")
        return None
        
    url_col_name = url_cols[0]
    if len(url_cols) > 1:
        st.info(f"Multiple URL columns found. Using first one: `{url_col_name}`")
    else:
        st.info(f"Using URL column: `{url_col_name}`")
    
    products = []
    with st.spinner(f"Processing {len(_obs_table)} HEASARC results..."):
        for row in _obs_table:
            url = row[url_col_name]
            if url and isinstance(url, str):
                filename = url.split('/')[-1]
                if not filename:
                    filename = f"{row.get('OBSID', 'unknown_obs_id')}_data"
                    
                products.append({
                    "productFilename": filename,
                    "productType": row.get('PRODUCT_TYPE', 'N/A'),
                    "obs_id": row.get('OBSID', 'unknown_obs_id'),
                    "size": -1,  # HEASARC query doesn't provide file size
                    "url": url
                })

    if not products:
        st.warning("No valid data URLs found in HEASARC results.")
        return None
    
    AstropyTable = _import_astropy_table()
    return AstropyTable(products)


def download_mast_data_st(products_to_download, download_dir):
    """Download MAST data and return the manifest."""
    try:
        # FIX 1: Ensure directory exists, OK if it already does. Catch permissions errors.
        os.makedirs(download_dir, exist_ok=True)
    except OSError as e:
        st.error(f"Failed to create directory {download_dir}: {e}")
        return None
        
    try:
        progress_bar = st.progress(0, text="Starting MAST download...")
        
        # Note: download_products is optimized but doesn't offer a simple
        # hook for a file-by-file progress bar. Lazy-import Observations here.
        Observations = _import_mast()
        manifest = Observations.download_products(products_to_download, download_dir=download_dir)
        
        progress_bar.progress(1.0, text="MAST Download complete!")
        st.success("MAST Download complete!")
        return manifest
    except Exception as e:
        # This catch is for the astroquery download part
        st.error(f"An error occurred during MAST download: {e}")
        return None

# --- NEW: Helper for parallel HEASARC download ---
def download_one_heasarc_file(product, download_dir):
    """Helper function to download a single file. Runs in a thread."""
    url = product['url']
    filename = product['productFilename']
    local_path = os.path.join(download_dir, filename)
    
    status = "COMPLETE"
    message = "N/A"
    
    try:
        download_file = _import_download_file()
        download_file(url, local_path, cache=False, show_progress=False, timeout=300)
    except Exception as e:
        status = "ERROR"
        message = str(e)
        
    return {
        "Archive": "HEASARC",
        "Status": status,
        "Local Path": local_path,
        "Message": message
    }

# --- UPDATED: Parallel HEASARC Download ---
def download_heasarc_data_st(products_to_download, download_dir):
    """Download HEASARC data in parallel and return the manifest."""
    try:
        # FIX 1: Ensure directory exists, OK if it already does. Catch permissions errors.
        os.makedirs(download_dir, exist_ok=True)
    except OSError as e:
        st.error(f"Failed to create directory {download_dir}: {e}")
        return None
        
    manifest_data = []
    progress_bar = st.progress(0, text="Starting parallel download...")
    
    MAX_WORKERS = 10
    total_files = len(products_to_download)
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [
            executor.submit(download_one_heasarc_file, product, download_dir)
            for product in products_to_download
        ]
        
        for i, future in enumerate(concurrent.futures.as_completed(futures)):
            try:
                result = future.result()
                manifest_data.append(result)
                if result['Status'] == "ERROR":
                    st.warning(f"Failed to download: {os.path.basename(result['Local Path'])} - {result['Message']}")
            except Exception as e:
                st.error(f"A download task failed unexpectedly: {e}")
            
            percent_complete = (i + 1) / total_files
            progress_bar.progress(percent_complete, text=f"Downloading... ({i+1}/{total_files})")
        
    progress_bar.empty()
    st.success("HEASARC Download complete!")
    AstropyTable = _import_astropy_table()
    return AstropyTable(manifest_data)

# --- Helper function to create a zip file in memory ---
def create_zip_in_memory(manifest_df):
    """
    Takes the manifest DataFrame, reads the files from 'Local Path',
    and zips them into an in-memory buffer.
    """
    buffer = io.BytesIO()
    
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for index, row in manifest_df.iterrows():
            local_path = row['Local Path']
            if row['Status'] == 'COMPLETE' and os.path.exists(local_path):
                arcname = os.path.basename(local_path)
                try:
                    zip_file.write(local_path, arcname=arcname)
                except Exception as e:
                    st.warning(f"Could not add {arcname} to zip: {e}")
                    
    buffer.seek(0)
    return buffer


def create_zip_on_disk(manifest_df):
    """Create a ZIP file on disk containing the successful files and
    return the path to the temporary archive.
    """
    import tempfile

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.zip')
    tmp_path = tmp.name
    tmp.close()

    with zipfile.ZipFile(tmp_path, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for index, row in manifest_df.iterrows():
            local_path = row['Local Path']
            if row['Status'] == 'COMPLETE' and os.path.exists(local_path):
                arcname = os.path.basename(local_path)
                try:
                    zip_file.write(local_path, arcname=arcname)
                except Exception as e:
                    st.warning(f"Could not add {arcname} to zip: {e}")

    return tmp_path


def preview_fits_file(local_path):
    """Return a PNG BytesIO buffer for a local FITS file suitable for st.image.
    If the file cannot be read or is not an image, return None.
    """
    try:
        from astropy.io import fits
        import numpy as np
        from PIL import Image
        import io as _io
    except Exception as e:
        st.warning(f"Preview unavailable: missing library ({e})")
        return None

    try:
        with fits.open(local_path, memmap=False) as hdul:
            data = hdul[0].data
            if data is None:
                return None
            # Reduce to 2D
            img = data
            while getattr(img, 'ndim', 0) > 2:
                img = img[0]

            # Downsample for preview
            if img.shape[0] > 512 or img.shape[1] > 512:
                factor0 = max(1, img.shape[0] // 512)
                factor1 = max(1, img.shape[1] // 512)
                img_small = img[::factor0, ::factor1]
            else:
                img_small = img

            img_small = np.nan_to_num(img_small, nan=0.0, posinf=0.0, neginf=0.0)
            mn = float(np.min(img_small))
            mx = float(np.max(img_small))
            if mx == mn:
                scaled = (img_small * 0).astype('uint8')
            else:
                scaled = ((img_small - mn) / (mx - mn) * 255).astype('uint8')

            pil = Image.fromarray(scaled)
            buf = _io.BytesIO()
            pil.save(buf, format='PNG')
            buf.seek(0)
            return buf
    except Exception as e:
        st.warning(f"Could not generate preview for {os.path.basename(local_path)}: {e}")
        return None

# =============================================================================
# Streamlit UI
# =============================================================================

st.set_page_config(layout="wide", page_title="Astronomy Archive Downloader")

# --- NEW: Header ---
col1, col2 = st.columns([1, 6])
with col1:
    # Use a project-local image if available, otherwise skip the image so the
    # app doesn't error on other machines.
    try:
        local_logo = os.path.join(os.path.dirname(__file__), "assets", "astrosapiens1.png")
    except NameError:
        # __file__ may not be defined in some environments; fall back to cwd
        local_logo = os.path.join(os.getcwd(), "assets", "astrosapiens1.png")

    if os.path.exists(local_logo):
        st.image(local_logo, width=100)
    else:
        # Leave the space blank if there's no logo available
        st.write("")
with col2:
    st.title("Astronomy Archive Downloader")
    st.caption("A product by Astrosapiens for `astroquery`")


# --- Pagination Constants ---
PAGE_SIZE = 50

# --- Initialize Session State ---
if 'products_table' not in st.session_state:
    st.session_state.products_table = None # Original Astropy table
if 'products_df' not in st.session_state:
    st.session_state.products_df = None # Full Pandas DF with 'Select' column
if 'manifest' not in st.session_state:
    st.session_state.manifest = None
if 'page_number' not in st.session_state:
    st.session_state.page_number = 1
if 'archive_name' not in st.session_state:
    st.session_state.archive_name = "MAST"

# --- Sidebar for Search Parameters ---
st.sidebar.header("Step 1: Search Parameters")
st.session_state.archive_name = st.sidebar.selectbox("Choose Archive", ["MAST", "HEASARC"], key="archive_select")
archive_name = st.session_state.archive_name # Get value from session state
download_dir = st.sidebar.text_input("Download Directory", f"{archive_name.lower()}_downloads")

st.sidebar.caption("Tip: More specific queries are *much* faster!")

args = SimpleNamespace()
args.download_dir = download_dir
# --- Quick sample searches ---
st.sidebar.markdown("### Quick sample searches")

def _set_preset_m42():
    # Set values for a simple M42 search
    st.session_state.setdefault('archive_select', 'MAST')
    st.session_state['archive_select'] = 'MAST'
    st.session_state['Target Name'] = 'M42'
    st.session_state['Search Radius'] = '0.2 deg'
    # clear advanced MAST fields
    st.session_state['mast_mission'] = st.session_state.get('mast_mission', '')
    st.session_state['mast_instrument'] = st.session_state.get('mast_instrument', '')

def _set_preset_jwst_nircam():
    st.session_state.setdefault('archive_select', 'MAST')
    st.session_state['archive_select'] = 'MAST'
    st.session_state['Target Name'] = ''
    st.session_state['Search Radius'] = '0.1 deg'
    st.session_state['mast_mission'] = 'JWST'
    st.session_state['mast_instrument'] = 'NIRCam'

def _set_preset_tess():
    st.session_state.setdefault('archive_select', 'MAST')
    st.session_state['archive_select'] = 'MAST'
    st.session_state['Target Name'] = ''
    st.session_state['Search Radius'] = '0.5 deg'
    st.session_state['mast_mission'] = 'TESS'

def _set_preset_rosat():
    st.session_state.setdefault('archive_select', 'HEASARC')
    st.session_state['archive_select'] = 'HEASARC'
    st.session_state['Target Name'] = 'M42'
    st.session_state['HEASARC Table/Mission'] = 'ROSAT'

qcol1, qcol2 = st.sidebar.columns(2)
with qcol1:
    st.button("M42 (MAST)", on_click=_set_preset_m42)
with qcol2:
    st.button("JWST NIRCam", on_click=_set_preset_jwst_nircam)

qcol3, qcol4 = st.sidebar.columns(2)
with qcol3:
    st.button("TESS (Quick)", on_click=_set_preset_tess)
with qcol4:
    st.button("ROSAT (HEASARC)", on_click=_set_preset_rosat)

# --- Archive-Specific UI ---
if archive_name == "MAST":
    st.sidebar.subheader("MAST Basic Search")
    query_type = st.sidebar.radio("Search by", ["Target Name", "Observation ID"])
    if query_type == "Target Name":
        args.target_name = st.sidebar.text_input("Target Name", "M42")
        args.radius = st.sidebar.text_input("Search Radius", "0.2 deg")
        args.obs_id = None
    else:
        args.obs_id = st.sidebar.text_input("Observation ID", "tess-s0001-1-1")
        args.target_name = None
        args.radius = None
    
    with st.sidebar.expander("Advanced Search Options (MAST)"):
        args.mission = st.text_input("Mission (e.g., JWST, TESS)", key="mast_mission")
        args.instrument = st.text_input("Instrument (e.g., NIRCAM, MIRI)", key="mast_instrument")
        args.filters = st.text_input("Filters (e.g., F200W)", key="mast_filters")
        args.proposal_id = st.text_input("Proposal ID", key="mast_proposal_id")
        args.t_min = st.date_input("Start Date", value=None, key="mast_t_min")
        args.t_max = st.date_input("End Date", value=None, key="mast_t_max")
        # Add non-MAST args as None
        args.mission_table = None
        args.resultmax = None

elif archive_name == "HEASARC":
    st.sidebar.subheader("HEASARC Basic Search")
    args.target_name = st.sidebar.text_input("Target Name", "M42")
    args.mission_table = st.sidebar.text_input("HEASARC Table/Mission", "ROSAT")
    args.radius = st.sidebar.text_input("Search Radius", "0.2 deg")
    
    with st.sidebar.expander("Advanced Search Options (HEASARC)"):
        args.resultmax = st.number_input("Max Results", min_value=1, value=1000, step=100, key="heasarc_resultmax")
        args.t_min = st.date_input("Start Date", value=None, key="heasarc_t_min")
        args.t_max = st.date_input("End Date", value=None, key="heasarc_t_max")
        # Add non-HEASARC args as None
        args.mission = None
        args.instrument = None
        args.filters = None
        args.proposal_id = None
        args.obs_id = None


# --- Search Button ---
if st.sidebar.button("Search Archive", type="primary"):
    # Clear previous results
    st.session_state.products_table = None
    st.session_state.products_df = None
    st.session_state.manifest = None
    st.session_state.page_number = 1
    
    obs_table = None
    if archive_name == "MAST":
        obs_table = query_mast_st(args)
    elif archive_name == "HEASARC":
        obs_table = query_heasarc_st(args)
        
    if obs_table is not None:
        st.info(f"Found {len(obs_table)} observations. Now fetching product lists...")
        products = None
        if archive_name == "MAST":
            products = get_mast_products_st(obs_table)
        elif archive_name == "HEASARC":
            products = get_heasarc_products_st(obs_table)
        
        if products is not None:
            products_df = products.to_pandas()
            if 'Select' not in products_df.columns:
                products_df.insert(0, "Select", False)
            
            # FIX 2: Dynamically build the list of columns to show first
            # This prevents a crash if a column name is missing from the table
            base_cols = ["Select", "productFilename", "productType", "obs_id", "size"]
            cols_to_show = [col for col in base_cols if col in products_df.columns]
            other_cols = [col for col in products_df.columns if col not in cols_to_show]
            products_df = products_df[cols_to_show + other_cols]
            
            st.session_state.products_table = products
            st.session_state.products_df = products_df
            st.session_state.download_dir = download_dir
            # Don't rerun, let the tabs be drawn
        else:
            st.warning("No downloadable products found for these observations.")
    else:
        st.warning("No observations found for your query.")

# --- NEW: Main Area with Tabs ---
tab1, tab2 = st.tabs(["Search Results", "Download Report"])

with tab1:
    # --- Main Area for Results and Download (NOW WITH PAGINATION) ---
    if st.session_state.products_df is not None:
        st.header("Step 2: Select Files to Download")
        
        products_df = st.session_state.products_df
        total_products = len(products_df)
        total_pages = math.ceil(total_products / PAGE_SIZE)
        
        st.info(f"Found **{total_products}** total products from {archive_name}.")
        
        if total_pages > 1:
            st.write(f"Showing page **{st.session_state.page_number}** of **{total_pages}**")
            st.session_state.page_number = st.number_input(
                "Page", 
                min_value=1, 
                max_value=total_pages, 
                value=st.session_state.page_number,
                step=1,
                key="page_selector"
            )
        
        start_idx = (st.session_state.page_number - 1) * PAGE_SIZE
        end_idx = min(start_idx + PAGE_SIZE, total_products)
        df_slice = products_df.iloc[start_idx:end_idx].copy()

        # Add a "Select all visible" checkbox for the current page
        if st.checkbox("Select all visible", key="select_all"):
            df_slice["Select"] = True
        
        edited_slice = st.data_editor(
            df_slice,
            key="selection_table",
            hide_index=True,
            column_config={
                "Select": st.column_config.CheckboxColumn(required=True),
                "size": st.column_config.NumberColumn("Size (bytes)", format="%d"),
            },
            use_container_width=True,
            height=(min(PAGE_SIZE, len(df_slice)) + 1) * 35 + 3 
        )
        
        st.session_state.products_df.iloc[start_idx:end_idx] = edited_slice
        
        selected_rows = st.session_state.products_df[st.session_state.products_df["Select"] == True]
        
        if len(selected_rows) > 0:
            st.header("Step 3: Confirm Download")
            
            selected_indices = list(selected_rows.index)
            products_to_download = st.session_state.products_table[selected_indices]
            
            # Calculate total size and file counts
            total_size_mb = 0
            total_files = len(products_to_download)
            known_size_files = 0
            if 'size' in products_to_download.colnames:
                sizes = products_to_download['size']
                known_sizes = sizes[sizes > 0]
                total_size_mb = known_sizes.sum() / (1024*1024)
                known_size_files = len(known_sizes)

            size_info = []
            if total_size_mb > 0:
                size_info.append(f"**Total size:** {total_size_mb:.1f} MB")
                if known_size_files < total_files:
                    size_info.append(f"(for {known_size_files} of {total_files} files)")
            else:
                size_info.append("**Total size:** N/A (size info not provided)")
            
            size_str = " ".join(size_info)

            st.info(
                f"You have selected **{len(products_to_download)}** files.\n\n"
                f"**Total size:** {size_str}\n\n"
                f"**Download to:** `{st.session_state.download_dir}`"
            )
            
            if st.button("Download Selected Files", type="primary"):
                st.session_state.manifest = None
                manifest_result = None
                
                with st.spinner(f"Downloading {len(products_to_download)} files..."):
                    if archive_name == "MAST":
                        manifest_result = download_mast_data_st(products_to_download, st.session_state.download_dir)
                    elif archive_name == "HEASARC":
                        manifest_result = download_heasarc_data_st(products_to_download, st.session_state.download_dir)
                
                if manifest_result is not None:
                    st.session_state.manifest = manifest_result.to_pandas()
                    st.session_state.products_table = None
                    st.session_state.products_df = None
                    st.session_state.page_number = 1
                    st.success("Download complete! Click the 'Download Report' tab to get your files.")
                    st.rerun()
    else:
        st.info("Run a search in the sidebar to see results here.")

with tab2:
    # --- MODIFIED: Download Report ---
    if st.session_state.manifest is not None:
        st.header("Download Report")
        
        manifest_df = st.session_state.manifest
        st.dataframe(manifest_df, use_container_width=True)
        
        successful_downloads = manifest_df[manifest_df['Status'] == 'COMPLETE']
        
        # FIX 3: Add a check for the case where all downloads failed
        if successful_downloads.empty and not manifest_df.empty:
            st.error("All selected file downloads failed. Please check the 'Status' and 'Message' columns in the report above.")
        
        if not successful_downloads.empty:
            st.subheader(f"Download Your Files ({len(successful_downloads)} successful)")
            
            st.info("Download all successfully transferred files as a single .zip archive.")
            with st.spinner("Compressing files into a ZIP on disk..."):
                zip_path = create_zip_on_disk(successful_downloads)
                try:
                    with open(zip_path, 'rb') as f:
                        zip_bytes = f.read()
                    st.download_button(
                        label=f"Download All ({len(successful_downloads)} files) as .zip",
                        data=zip_bytes,
                        file_name=f"{archive_name.lower()}_download.zip",
                        mime="application/zip",
                        type="primary"
                    )
                except Exception as e:
                    st.error(f"Failed to prepare ZIP for download: {e}")
            
            # FIX 4: Limit the number of individual download links to prevent UI freeze
            MAX_INDIVIDUAL_LINKS = 100
            with st.expander("Download Individual Files"):
                
                if len(successful_downloads) > MAX_INDIVIDUAL_LINKS:
                    st.warning(f"Showing only the first {MAX_INDIVIDUAL_LINKS} download links. Please use the 'Download All as .zip' button for the full set.")
                
                for index, row in successful_downloads.head(MAX_INDIVIDUAL_LINKS).iterrows():
                    local_path = row['Local Path']
                    file_name = os.path.basename(local_path)
                    
                    try:
                        with open(local_path, "rb") as f:
                            file_data = f.read()
                        
                        cols = st.columns([4,1])
                        with cols[0]:
                            st.write(file_name)
                        with cols[1]:
                            st.download_button(
                                label="DL",
                                data=file_data,
                                file_name=file_name,
                                mime="application/octet-stream"
                            )

                        # Show a small preview for FITS files when available
                        if file_name.lower().endswith(('.fits', '.fit', '.fz')):
                            buf = preview_fits_file(local_path)
                            if buf is not None:
                                st.image(buf, width=300)
                    except FileNotFoundError:
                        st.error(f"Could not find file for download: {file_name}")
                    except Exception as e:
                        st.error(f"Error reading {file_name} for download: {e}")

        if st.button("Start New Search"):
            st.session_state.manifest = None
            st.session_state.products_table = None
            st.session_state.products_df = None
            st.session_state.page_number = 1
            st.rerun()
    else:
        st.info("After you download files, your report will appear here.")