"""
A robust Python script to visualize a FITS file.

This script uses astropy and matplotlib to open a FITS file, find the
first valid image extension, apply appropriate astronomical scaling (ZScale)
and a logarithmic stretch, and display the image with a colorbar.

It can handle 2D images as well as 3D data cubes (by showing the first slice).

Requirements:
    pip install astropy matplotlib numpy
    
Usage:
    python fits_viewer.py /path/to/your/image.fits
"""

import sys
import argparse
import warnings
import numpy as np
import matplotlib.pyplot as plt
from astropy.io import fits
from astropy.visualization import (
    ImageNormalize, 
    ZScaleInterval, 
    LogStretch,
    MinMaxInterval,
    LinearStretch
)
import os
from mpl_toolkits.axes_grid1 import make_axes_locatable

def find_first_image_hdu(hdu_list):
    """
    Finds the first HDU in the list that contains valid image data.
    
    Args:
        hdu_list (astropy.io.fits.HDUList): The opened FITS file object.
        
    Returns:
        astropy.io.fits.ImageHDU or None: The first valid HDU, or None if not found.
    """
    primary_hdu = hdu_list[0]
    
    # Case 1: Primary HDU has image data (common case)
    if isinstance(primary_hdu, (fits.PrimaryHDU, fits.ImageHDU)) and primary_hdu.data is not None:
        if primary_hdu.data.ndim >= 2:
            return primary_hdu
            
    # Case 2: Primary HDU is empty, check other extensions
    for hdu in hdu_list[1:]:
        if isinstance(hdu, fits.ImageHDU) and hdu.data is not None:
            if hdu.data.ndim >= 2:
                return hdu
                
    return None

def get_image_data(hdu):
    """
    Extracts 2D image data from an HDU, handling 3D+ cubes by slicing.
    
    Args:
        hdu (astropy.io.fits.ImageHDU): The HDU containing the data.
        
    Returns:
        numpy.ndarray or None: A 2D numpy array, or None if data is invalid.
    """
    data = hdu.data
    
    if data is None:
        print(f"Error: HDU '{hdu.name}' has no data.", file=sys.stderr)
        return None
        
    if data.ndim == 2:
        print(f"HDU '{hdu.name}' is a 2D image. Displaying...")
        return data
    elif data.ndim >= 3:
        # Slice the data. For a 3D cube [Z, Y, X], this takes the first Z slice.
        # This is a robust way to handle 3D, 4D, etc. cubes.
        image_slice = data[0]
        while image_slice.ndim > 2:
            image_slice = image_slice[0]
            
        print(f"Warning: HDU '{hdu.name}' is a {data.ndim}D data cube.")
        print(f"Displaying the first 2D slice (index 0).")
        return image_slice
    else:
        print(f"Error: HDU '{hdu.name}' data has < 2 dimensions.", file=sys.stderr)
        return None

def plot_image(image_data, filename):
    """
    Plots the 2D image data using matplotlib with astronomical scaling.
    
    Args:
        image_data (numpy.ndarray): The 2D data to plot.
        filename (str): The original name of the FITS file for the title.
    """
    
    # Handle potential NaN/Inf values which crash matplotlib
    # Replace NaNs with the minimum finite value in the image
    if not np.isfinite(image_data).all():
        print("Warning: Image contains NaN/Inf values. Replacing them for display.")
        min_val = np.nanmin(image_data[np.isfinite(image_data)])
        if min_val is np.nan:  # Handle case where image is all NaN
            min_val = 0
        image_data = np.nan_to_num(image_data, nan=min_val, posinf=min_val, neginf=min_val)

    # --- Smart Scaling ---
    # ZScale is robust for most astronomical images
    # Use simple MinMax if ZScale fails (e.g., on a flat-field image)
    try:
        interval = ZScaleInterval()
        vmin, vmax = interval.get_limits(image_data)
        stretch = LogStretch()
        print(f"Applying ZScale normalization (min={vmin:.2f}, max={vmax:.2f}) with LogStretch.")
    except Exception:
        print("Warning: ZScale failed. Falling back to MinMax scaling.")
        interval = MinMaxInterval()
        vmin, vmax = interval.get_limits(image_data)
        stretch = LinearStretch()
    
    if vmin == vmax: # Handle constant image
        print("Warning: Image data is constant. Using simple linear scale.")
        vmin = vmin - 1
        vmax = vmax + 1
        stretch = LinearStretch()

    norm = ImageNormalize(image_data, interval=interval, stretch=stretch)

    # --- Plotting ---
    fig, ax = plt.subplots(figsize=(10, 8))
    
    # Use origin='lower' to match FITS standard (origin at bottom-left)
    im = ax.imshow(image_data, norm=norm, origin='lower', cmap='gray_r', aspect='auto')
    
    ax.set_title(f"FITS Image: {os.path.basename(filename)}")
    ax.set_xlabel("X Pixel")
    ax.set_ylabel("Y Pixel")
    
    # Add a colorbar
    divider = make_axes_locatable(ax)
    cax = divider.append_axes("right", size="5%", pad=0.1)
    fig.colorbar(im, cax=cax, orientation='vertical', label='Scaled Intensity')
    
    # Show grid
    ax.grid(False)
    
    print("Displaying plot. Close the plot window to exit.")
    plt.tight_layout()
    plt.show()

def main():
    """
    Main function to parse arguments and drive the visualization.
    """
    # Note: helper imports moved to module level so plotting helpers are
    # available to the plotting routines.
    # --- Argument Parsing ---
    parser = argparse.ArgumentParser(
        description="Display a FITS file using astropy and matplotlib.",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "filename",
        type=str,
        help="The path to the FITS file to display."
    )
    args = parser.parse_args()

    # --- FITS File Handling ---
    try:
        # Use a context manager to ensure the file is closed
        with fits.open(args.filename) as hdu_list:
            
            # 1. Find the first valid image HDU
            image_hdu = find_first_image_hdu(hdu_list)
            
            if image_hdu is None:
                print(f"Error: No valid image HDUs found in '{args.filename}'.", file=sys.stderr)
                sys.exit(1)
                
            # 2. Extract 2D data, slicing cubes if necessary
            image_data = get_image_data(image_hdu)
            
            if image_data is None:
                sys.exit(1)
                
        # 3. Plot the data
        # We plot outside the 'with' block as we only need the data array
        plot_image(image_data, args.filename)

    except FileNotFoundError:
        print(f"Error: File not found at '{args.filename}'", file=sys.stderr)
        sys.exit(1)
    except (IOError, OSError) as e:
        print(f"Error: Could not read FITS file '{args.filename}'. File may be corrupt.", file=sys.stderr)
        print(f"Details: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"An unexpected error occurred: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    # Suppress informational warnings from astropy FITS I/O
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", fits.verify.VerifyWarning)
        main()
