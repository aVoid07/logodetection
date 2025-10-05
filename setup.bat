@echo off
REM setup.bat - Quick setup script for Windows

echo ========================================
echo Logo Redaction MVP - Setup Script
echo ========================================
echo.

REM Check if Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH
    echo Please install Python 3.8 or later from python.org
    pause
    exit /b 1
)

echo [1/5] Python found
python --version

echo.
echo [2/5] Installing Python dependencies...
pip install opencv-python numpy pillow pdf2image

echo.
echo [3/5] Creating logos directory...
if not exist logos mkdir logos

echo.
echo [4/5] Generating sample logos...
python create_test_logos.py

echo.
echo [5/5] Creating test document...
python create_test_image.py

echo.
echo ========================================
echo Setup Complete!
echo ========================================
echo.
echo IMPORTANT: For PDF support, you need Poppler:
echo   Download: https://github.com/oschwartz10612/poppler-windows/releases/
echo   Extract and add bin folder to PATH
echo.
echo Optional: Install EasyOCR for keyword detection
echo   pip install easyocr
echo.
echo Quick Test:
echo   python redact_catalog_mvp.py -f test_document.jpg
echo.
pause
