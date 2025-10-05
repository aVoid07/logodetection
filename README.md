# Logo and Face Redaction MVP

High-precision document redaction tool that detects and redacts company logos, faces, and trademark keywords using computer vision techniques.

## Features

- **Logo Detection**: Multi-scale and multi-rotation template matching with optional ORB feature matching
- **Face Detection**: Optional Haar cascade-based face detection
- **OCR Keywords**: Optional detection of trademark/copyright keywords (©, ®, ™, Inc, LLC, etc.)
- **True Redaction**: Solid black rectangles (not reversible blurring)
- **PDF Support**: Rasterizes PDF pages, redacts, and rebuilds as image-based PDF
- **Multiple Formats**: Supports JPG, PNG, and PDF files

## Requirements

### Python Dependencies

```bash
pip install opencv-python numpy pillow pdf2image
```

Optional dependencies:

```bash
pip install easyocr  # For OCR keyword detection
```

### System Requirements

**Poppler** (required for PDF processing):

- **Windows**: Download from https://github.com/oschwartz10612/poppler-windows/releases/
  - Extract and add `bin` folder to PATH, or use `--poppler-path` argument
- **macOS**: `brew install poppler`
- **Linux**: `sudo apt-get install poppler-utils`

## Quick Start

### 1. Setup Logo Templates

Place your company logo PNG files in the `./logos` directory:

```bash
mkdir logos
# Add your logo files: logos/company_logo.png
```

### 2. Basic Usage

```bash
# Redact a single PDF
python redact_catalog_mvp.py -f document.pdf

# Redact an image with face detection
python redact_catalog_mvp.py -f photo.jpg --faces

# Process entire directory recursively
python redact_catalog_mvp.py -d ./documents --recursive --outdir output

# Enable all detection methods
python redact_catalog_mvp.py -f document.pdf --faces --ocr
```

## Command-Line Options

### Input/Output

```
-f, --file FILE          Process a single file
-d, --dir DIRECTORY      Process all files in directory
-r, --recursive          Recursively process subdirectories
--outdir DIR             Output directory (default: masked_output)
--suffix SUFFIX          Output file suffix (default: _masked)
```

### PDF Options

```
--dpi DPI                DPI for PDF rasterization (default: 200)
--poppler-path PATH      Path to Poppler binaries (Windows)
```

### Detection Options

```
--faces                  Enable face detection (default: off)
--ocr                    Enable OCR keyword detection (default: off)
--method METHOD          Detection method: template | template+orb (default: template+orb)
```

### Template Matching Parameters

```
--tmpl-th THRESHOLD      Template correlation threshold 0-1 (default: 0.75)
--scales SCALES          Scale factors, comma-separated (default: 0.5,0.75,1.0,1.25)
--rotations ANGLES       Rotation angles in degrees (default: 0,15,-15)
```

### Post-Processing

```
--nms-iou THRESHOLD      IoU threshold for NMS (default: 0.3)
--min-area PIXELS        Minimum detection area (default: 200)
--padding PIXELS         Padding around detections (default: 12)
```

### Catalog

```
--logos-dir DIR          Logo templates directory (default: ./logos)
```

### Debugging

```
--verbose                Enable verbose logging
```

## Examples

### Example 1: Basic Logo Redaction

```bash
python redact_catalog_mvp.py -f company_report.pdf
```

Detects logos from `./logos` directory using template+ORB matching.

### Example 2: High-Precision Logo Detection

```bash
python redact_catalog_mvp.py -f document.pdf --method template --tmpl-th 0.85 --scales 0.75,1.0,1.25,1.5
```

Uses only template matching with higher threshold and more scale variations.

### Example 3: Comprehensive Redaction

```bash
python redact_catalog_mvp.py -f sensitive_doc.pdf --faces --ocr --padding 20
```

Detects logos, faces, and trademark keywords with extra padding.

### Example 4: Batch Processing

```bash
python redact_catalog_mvp.py -d ./incoming_docs --recursive --outdir ./redacted --dpi 300
```

Processes all documents recursively at high resolution.

### Example 5: Image Redaction

```bash
python redact_catalog_mvp.py -f screenshot.png --faces
```

Redacts faces and logos from a screenshot.

## How It Works

### Pipeline Overview

1. **Load Image/PDF**: For PDFs, rasterize pages at specified DPI using pdf2image
2. **Logo Detection**:
   - **Template Matching**: Multi-scale and multi-rotation cv2.matchTemplate with TM_CCOEFF_NORMED
   - **ORB Matching** (optional): Feature-based matching with homography refinement
3. **Face Detection** (optional): Haar cascade frontal face detector
4. **OCR Keywords** (optional): EasyOCR scans for trademark/copyright terms
5. **Merge & Filter**: Combine all detections, filter by minimum area
6. **NMS**: Apply Non-Maximum Suppression to remove overlapping detections
7. **Redact**: Draw solid black rectangles with padding over detected regions
8. **Save**:
   - Images: Save redacted image with suffix
   - PDFs: Rebuild as rasterized multi-page PDF (no selectable text)

### Detection Methods

#### Template Matching

- Converts templates and images to grayscale
- Tests multiple scales (0.5x to 1.25x by default)
- Tests multiple rotations (0°, ±15° by default)
- Uses normalized cross-correlation (TM_CCOEFF_NORMED)
- Threshold filters weak matches

#### ORB Feature Matching

- Detects ORB keypoints and descriptors
- Brute-force matching with Hamming distance
- Lowe's ratio test (0.75) for good matches
- RANSAC homography estimation
- Refines bounding box from matched keypoint locations

#### Face Detection

- OpenCV Haar Cascade (haarcascade_frontalface_default.xml)
- Multi-scale detection with configurable parameters
- Works on grayscale images

#### OCR Keywords

- EasyOCR with English language model
- Searches for: ©, ®, ™, Inc, LLC, Ltd, Corp, Co., "All Rights Reserved"
- Returns bounding boxes for matched text regions

### Output Format

- **Images**: Same format as input (JPG/PNG) with `_masked` suffix
- **PDFs**: Rasterized PDF (no vector graphics or selectable text)
- Output preserves original dimensions and quality

## Troubleshooting

### "pdf2image not installed"

```bash
pip install pdf2image
# Also install Poppler (see Requirements section)
```

### "Poppler not found"

Windows: Download Poppler and either:

1. Add to PATH: Add `poppler-xx/bin` to system PATH
2. Use argument: `--poppler-path "C:\path\to\poppler\bin"`

### "No templates loaded"

Ensure `./logos` directory exists and contains PNG files:

```bash
mkdir logos
# Add at least one .png file
```

### Low Detection Rate

- Try lower threshold: `--tmpl-th 0.65`
- Add more scales: `--scales 0.4,0.6,0.8,1.0,1.2,1.4`
- Add more rotations: `--rotations -30,-15,0,15,30`
- Enable ORB fallback: `--method template+orb`

### Too Many False Positives

- Increase threshold: `--tmpl-th 0.85`
- Increase minimum area: `--min-area 500`
- Reduce NMS IoU: `--nms-iou 0.2`

### Memory Issues with Large PDFs

- Reduce DPI: `--dpi 150`
- Process pages individually (manually split PDF)

## Performance Notes

- **CPU-Only**: All operations run on CPU (no GPU required)
- **Template Matching**: Fast, scales linearly with number of templates and scales
- **ORB Matching**: Slower, use when template matching alone is insufficient
- **OCR**: Slowest, use only when needed for keyword detection
- **PDF Processing**: Memory-intensive, scales with DPI and page count

## Testing

### Create Test Logo

```python
import cv2
import numpy as np

# Create a simple circular logo
img = np.ones((100, 100, 3), dtype=np.uint8) * 255
cv2.circle(img, (50, 50), 40, (0, 0, 255), -1)
cv2.putText(img, "LOGO", (20, 55), cv2.FONT_HERSHEY_BOLD, 0.7, (255, 255, 255), 2)
cv2.imwrite("logos/test_logo.png", img)
```

### Verify Installation

```bash
python -c "import cv2, numpy, PIL; print('Core dependencies OK')"
python -c "from pdf2image import convert_from_path; print('pdf2image OK')"
python -c "import easyocr; print('easyocr OK')"
```

## Limitations

- **Document Formats**: DOCX, XLSX, PPTX require manual conversion to PDF
- **Rotation**: Limited to specified angles (large rotations may be missed)
- **Scale**: Limited to specified scale range
- **Complex Logos**: Highly stylized or low-contrast logos may need tuning
- **PDF Output**: Rasterized (increases file size, removes text selectability)

## Advanced Usage

### Custom Logo Preprocessing

Edit `load_catalog()` function to add custom preprocessing:

- Bilateral filtering for noise reduction
- Adaptive thresholding for better edge detection
- Custom edge detection parameters

### Custom Detection Pipeline

Modify `process_image()` or `process_pdf()` to:

- Add custom detection methods
- Implement region-specific processing
- Add detection confidence visualization

### Integration

Use as a module:

```python
from redact_catalog_mvp import load_catalog, process_image
import argparse

# Setup
args = argparse.Namespace(
    method='template+orb',
    tmpl_th=0.75,
    scales=[0.75, 1.0, 1.25],
    rotations=[0],
    nms_iou=0.3,
    min_area=200,
    padding=12,
    faces=False,
    ocr=False
)

templates = load_catalog('./logos')
stats = process_image('input.jpg', 'output.jpg', templates, args)
print(f"Redacted {stats['kept']} regions")
```

## License

This is an MVP (Minimum Viable Product) for educational and evaluation purposes.

## Support

For issues:

1. Check that all dependencies are installed
2. Verify Poppler installation for PDF support
3. Test with sample images before processing large batches
4. Use `--verbose` flag for detailed logging
5. Start with default parameters and tune incrementally

## Changelog

### v1.0.0 (MVP)

- Multi-scale template matching
- ORB feature matching fallback
- Haar cascade face detection
- EasyOCR keyword detection
- PDF rasterization support
- NMS and filtering pipeline
- Comprehensive CLI interface
