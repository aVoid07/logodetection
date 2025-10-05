#!/bin/bash
# setup.sh - Quick setup script for Linux/macOS

echo "========================================"
echo "Logo Redaction MVP - Setup Script"
echo "========================================"
echo ""

# Check if Python is installed
if ! command -v python3 &> /dev/null; then
    echo "ERROR: Python 3 is not installed"
    echo "Please install Python 3.8 or later"
    exit 1
fi

echo "[1/5] Python found"
python3 --version

echo ""
echo "[2/5] Installing Python dependencies..."
pip3 install opencv-python numpy pillow pdf2image

echo ""
echo "[3/5] Creating logos directory..."
mkdir -p logos

echo ""
echo "[4/5] Generating sample logos..."
python3 create_test_logos.py

echo ""
echo "[5/5] Creating test document..."
python3 create_test_image.py

echo ""
echo "========================================"
echo "Setup Complete!"
echo "========================================"
echo ""
echo "IMPORTANT: For PDF support, install Poppler:"
echo "  macOS: brew install poppler"
echo "  Ubuntu/Debian: sudo apt-get install poppler-utils"
echo "  Fedora: sudo dnf install poppler-utils"
echo ""
echo "Optional: Install EasyOCR for keyword detection"
echo "  pip3 install easyocr"
echo ""
echo "Quick Test:"
echo "  python3 redact_catalog_mvp.py -f test_document.jpg"
echo ""
