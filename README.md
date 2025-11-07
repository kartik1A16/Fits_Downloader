# Astronomy Archive Downloader & FITS Viewer

A Python-based tool for downloading astronomical data from MAST/HEASARC archives and visualizing FITS files. Features a web interface for data access and a command-line FITS image viewer.

## Features

- Web interface for searching and downloading from MAST and HEASARC archives
- Command-line FITS image viewer with automatic scaling
- Support for 2D images and 3D data cubes
- Batch download capabilities
- Interactive data tables and file management

## Installation

```bash
# Clone the repository
git clone https://github.com/yourusername/visualizer.git
cd visualizer

# Create and activate virtual environment
python -m venv venv
.\\venv\\Scripts\\activate  # Windows
source venv/bin/activate    # Linux/Mac

# Install dependencies
pip install -r requirements.txt
```

## Usage

### Web Interface
```bash
streamlit run dapp.py
```
Then open http://localhost:8501 in your browser.

### FITS Viewer
```bash
python fits_viewer.py path/to/your/file.fits
```

## Dependencies

- streamlit, pandas - Web interface
- astropy, astroquery - Astronomy tools
- matplotlib, numpy - Visualization
- Pillow - Image processing

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Contributing

Contributions are welcome! Please see CONTRIBUTING.md for guidelines.
