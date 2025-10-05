# Logo Templates Directory

Place your company logo PNG files in this directory for detection.

## Guidelines:

- Use PNG format (transparent or opaque backgrounds)
- Minimum resolution: 50x50 pixels recommended
- Maximum resolution: 500x500 pixels recommended
- Clear, high-contrast logos work best
- Name files descriptively (e.g., `company_name.png`)

## Sample Logos:

This directory contains sample logo templates for testing:

- `sample_logo_1.png` - Generic circular logo
- `sample_logo_2.png` - Generic text-based logo
- `sample_logo_3.png` - Generic icon logo

## Adding Your Logos:

1. Export your company logos as PNG files
2. Place them in this directory
3. Run the redaction tool - it will automatically load all PNG files
4. Adjust `--tmpl-th` threshold if needed (default 0.75)

## Testing:

The script will load all .png files from this directory and use them as templates
for multi-scale, multi-rotation matching.
