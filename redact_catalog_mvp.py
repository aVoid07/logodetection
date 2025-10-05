#!/usr/bin/env python3
"""
redact_catalog_mvp.py - High-precision logo and face redaction MVP

Detects known company logos via template matching across multiple scales/rotations
with optional ORB feature matching fallback. Optionally detects faces using Haar
cascades. Redacts with solid black rectangles. Handles PDFs via rasterization.

Dependencies:
    pip install opencv-python numpy pillow pdf2image
    Optional: pip install easyocr
    System: Poppler (required for PDF processing)

Usage:
    python redact_catalog_mvp.py -f document.pdf --faces --ocr
    python redact_catalog_mvp.py -d ./docs --outdir output --recursive
"""

import argparse
import cv2
import glob
import logging
import numpy as np
import os
import sys
import time
from pathlib import Path
from typing import List, Tuple, Dict, Any, Optional

from PIL import Image

# Optional dependencies
try:
    from pdf2image import convert_from_path
    HAS_PDF2IMAGE = True
except ImportError:
    HAS_PDF2IMAGE = False
    print("Warning: pdf2image not installed. PDF processing disabled.")

try:
    import easyocr
    HAS_EASYOCR = True
except ImportError:
    HAS_EASYOCR = False

# Office document support
try:
    from docx import Document
    from docx.shared import Inches
    import io
    HAS_DOCX = True
except ImportError:
    HAS_DOCX = False

try:
    from openpyxl import load_workbook
    from openpyxl.drawing.image import Image as XLImage
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

try:
    from pptx import Presentation
    from pptx.util import Inches as PptxInches
    HAS_PPTX = True
except ImportError:
    HAS_PPTX = False

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ============================================================================
# CONSTANTS AND CONFIGURATION
# ============================================================================

SUPPORTED_IMAGE_FORMATS = {'.jpg', '.jpeg', '.png'}
SUPPORTED_DOC_FORMATS = {'.pdf', '.docx', '.xlsx', '.pptx'}
SUPPORTED_FORMATS = SUPPORTED_IMAGE_FORMATS | SUPPORTED_DOC_FORMATS

OCR_KEYWORDS = [
    '©', '®', '™', 'Inc', 'LLC', 'Ltd', 'Corp', 'Co.',
    'All Rights Reserved', 'Incorporated', 'Limited'
]

# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================

def compute_iou(box1: Tuple[int, int, int, int], 
                box2: Tuple[int, int, int, int]) -> float:
    """Compute Intersection over Union (IoU) between two boxes."""
    x1_1, y1_1, w1, h1 = box1
    x2_1, y2_1, w2, h2 = box2
    
    x1_2, y1_2 = x1_1 + w1, y1_1 + h1
    x2_2, y2_2 = x2_1 + w2, y2_1 + h2
    
    # Intersection rectangle
    xi1 = max(x1_1, x2_1)
    yi1 = max(y1_1, y2_1)
    xi2 = min(x1_2, x2_2)
    yi2 = min(y1_2, y2_2)
    
    inter_area = max(0, xi2 - xi1) * max(0, yi2 - yi1)
    
    # Union area
    box1_area = w1 * h1
    box2_area = w2 * h2
    union_area = box1_area + box2_area - inter_area
    
    if union_area == 0:
        return 0.0
    
    return inter_area / union_area


def nms(boxes: List[Dict[str, Any]], iou_threshold: float = 0.3) -> List[Dict[str, Any]]:
    """
    Apply Non-Maximum Suppression to remove overlapping detections.
    
    Args:
        boxes: List of detection dictionaries with keys: x, y, w, h, score, source, template_id
        iou_threshold: IoU threshold for suppression
    
    Returns:
        List of kept detection dictionaries
    """
    if not boxes:
        return []
    
    # Sort by score descending
    boxes = sorted(boxes, key=lambda b: b.get('score', 1.0), reverse=True)
    
    keep = []
    while boxes:
        current = boxes.pop(0)
        keep.append(current)
        
        current_box = (current['x'], current['y'], current['w'], current['h'])
        
        # Filter remaining boxes
        filtered = []
        for box in boxes:
            box_tuple = (box['x'], box['y'], box['w'], box['h'])
            iou = compute_iou(current_box, box_tuple)
            if iou < iou_threshold:
                filtered.append(box)
        
        boxes = filtered
    
    return keep


def rotate_image(image: np.ndarray, angle: float) -> Tuple[np.ndarray, np.ndarray]:
    """
    Rotate image by angle and return rotated image and transformation matrix.
    
    Args:
        image: Input image
        angle: Rotation angle in degrees
    
    Returns:
        Tuple of (rotated_image, rotation_matrix)
    """
    h, w = image.shape[:2]
    center = (w // 2, h // 2)
    
    # Get rotation matrix
    M = cv2.getRotationMatrix2D(center, angle, 1.0)
    
    # Calculate new image dimensions
    cos = np.abs(M[0, 0])
    sin = np.abs(M[0, 1])
    
    new_w = int((h * sin) + (w * cos))
    new_h = int((h * cos) + (w * sin))
    
    # Adjust rotation matrix for new center
    M[0, 2] += (new_w / 2) - center[0]
    M[1, 2] += (new_h / 2) - center[1]
    
    # Perform rotation
    rotated = cv2.warpAffine(image, M, (new_w, new_h), 
                             borderMode=cv2.BORDER_CONSTANT,
                             borderValue=(255, 255, 255))
    
    return rotated, M


# ============================================================================
# LOGO CATALOG LOADING
# ============================================================================

def load_catalog(logos_dir: str = './logos') -> List[Dict[str, Any]]:
    """
    Load logo templates from directory and preprocess for matching.
    
    Args:
        logos_dir: Path to directory containing logo PNG files
    
    Returns:
        List of template dictionaries with preprocessed variants
    """
    logos_path = Path(logos_dir)
    if not logos_path.exists():
        logger.warning(f"Logos directory not found: {logos_dir}")
        return []
    
    templates = []
    pattern = str(logos_path / '*.png')
    logo_files = glob.glob(pattern)
    
    logger.info(f"Loading {len(logo_files)} logo templates from {logos_dir}")
    
    for logo_file in logo_files:
        try:
            # Load template
            template = cv2.imread(logo_file, cv2.IMREAD_UNCHANGED)
            if template is None:
                logger.warning(f"Failed to load: {logo_file}")
                continue
            
            # Handle transparency (convert RGBA to RGB with white background)
            if template.shape[2] == 4:
                alpha = template[:, :, 3]
                rgb = template[:, :, :3]
                white_bg = np.ones_like(rgb) * 255
                alpha_factor = alpha[:, :, np.newaxis].astype(np.float32) / 255.0
                template = (rgb * alpha_factor + white_bg * (1 - alpha_factor)).astype(np.uint8)
            
            # Convert to BGR if needed
            if len(template.shape) == 2:
                template = cv2.cvtColor(template, cv2.COLOR_GRAY2BGR)
            
            # Preprocess: grayscale and edges
            gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
            edges = cv2.Canny(gray, 50, 150)
            
            h, w = template.shape[:2]
            template_id = Path(logo_file).stem
            
            templates.append({
                'id': template_id,
                'path': logo_file,
                'template': template,
                'gray': gray,
                'edges': edges,
                'width': w,
                'height': h
            })
            
            logger.debug(f"Loaded template: {template_id} ({w}x{h})")
            
        except Exception as e:
            logger.error(f"Error loading {logo_file}: {e}")
    
    logger.info(f"Successfully loaded {len(templates)} templates")
    return templates


# ============================================================================
# TEMPLATE MATCHING DETECTION
# ============================================================================

def detect_templates(image: np.ndarray,
                     templates: List[Dict[str, Any]],
                     threshold: float = 0.75,
                     scales: List[float] = [0.5, 0.75, 1.0, 1.25],
                     rotations: List[float] = [0, 15, -15]) -> List[Dict[str, Any]]:
    """
    Detect logos using multi-scale and multi-rotation template matching.
    
    Args:
        image: Input BGR image
        templates: List of template dictionaries from load_catalog()
        threshold: Correlation threshold for TM_CCOEFF_NORMED
        scales: List of scale factors to try
        rotations: List of rotation angles (degrees) to try
    
    Returns:
        List of detection dictionaries
    """
    detections = []
    
    # Preprocess image
    img_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    img_h, img_w = img_gray.shape
    
    for tmpl_dict in templates:
        template_id = tmpl_dict['id']
        tmpl_gray = tmpl_dict['gray']
        orig_h, orig_w = tmpl_dict['height'], tmpl_dict['width']
        
        # Try each scale
        for scale in scales:
            # Try each rotation
            for angle in rotations:
                try:
                    # Scale template
                    scaled_w = int(orig_w * scale)
                    scaled_h = int(orig_h * scale)
                    
                    if scaled_w < 10 or scaled_h < 10:
                        continue
                    if scaled_w > img_w or scaled_h > img_h:
                        continue
                    
                    scaled_tmpl = cv2.resize(tmpl_gray, (scaled_w, scaled_h))
                    
                    # Rotate template if needed
                    if angle != 0:
                        rotated_tmpl, _ = rotate_image(scaled_tmpl, angle)
                        rot_h, rot_w = rotated_tmpl.shape
                        if rot_w > img_w or rot_h > img_h:
                            continue
                        working_tmpl = rotated_tmpl
                        tmpl_w, tmpl_h = rot_w, rot_h
                    else:
                        working_tmpl = scaled_tmpl
                        tmpl_w, tmpl_h = scaled_w, scaled_h
                    
                    # Perform template matching
                    result = cv2.matchTemplate(img_gray, working_tmpl, cv2.TM_CCOEFF_NORMED)
                    
                    # Find all matches above threshold
                    loc = np.where(result >= threshold)
                    matches = list(zip(*loc[::-1]))  # (x, y) coordinates
                    
                    for pt in matches:
                        x, y = pt
                        score = result[y, x]
                        
                        detections.append({
                            'x': int(x),
                            'y': int(y),
                            'w': int(tmpl_w),
                            'h': int(tmpl_h),
                            'score': float(score),
                            'source': 'template',
                            'template_id': template_id,
                            'scale': scale,
                            'rotation': angle
                        })
                
                except Exception as e:
                    logger.debug(f"Template matching error for {template_id} "
                               f"scale={scale} angle={angle}: {e}")
    
    logger.debug(f"Template matching found {len(detections)} raw detections")
    return detections


# ============================================================================
# ORB FEATURE MATCHING
# ============================================================================

def detect_orb(image: np.ndarray,
               templates: List[Dict[str, Any]],
               min_matches: int = 10) -> List[Dict[str, Any]]:
    """
    Detect logos using ORB keypoint matching with homography refinement.
    
    Args:
        image: Input BGR image
        templates: List of template dictionaries
        min_matches: Minimum number of good matches to consider detection valid
    
    Returns:
        List of detection dictionaries with refined bounding boxes
    """
    detections = []
    
    # Initialize ORB detector
    orb = cv2.ORB_create(nfeatures=2000)
    
    # Compute keypoints and descriptors for image
    img_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    kp_img, des_img = orb.detectAndCompute(img_gray, None)
    
    if des_img is None or len(kp_img) == 0:
        logger.debug("No ORB keypoints found in image")
        return detections
    
    # BFMatcher with Hamming distance
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    
    for tmpl_dict in templates:
        try:
            template_id = tmpl_dict['id']
            tmpl_gray = tmpl_dict['gray']
            
            # Compute keypoints and descriptors for template
            kp_tmpl, des_tmpl = orb.detectAndCompute(tmpl_gray, None)
            
            if des_tmpl is None or len(kp_tmpl) < min_matches:
                continue
            
            # Match descriptors
            matches = bf.knnMatch(des_tmpl, des_img, k=2)
            
            # Apply Lowe's ratio test
            good_matches = []
            for match_pair in matches:
                if len(match_pair) == 2:
                    m, n = match_pair
                    if m.distance < 0.75 * n.distance:
                        good_matches.append(m)
            
            if len(good_matches) < min_matches:
                continue
            
            # Extract matched keypoint locations
            src_pts = np.float32([kp_tmpl[m.queryIdx].pt for m in good_matches]).reshape(-1, 1, 2)
            dst_pts = np.float32([kp_img[m.trainIdx].pt for m in good_matches]).reshape(-1, 1, 2)
            
            # Find homography with RANSAC
            M, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 5.0)
            
            if M is None:
                continue
            
            # Count inliers
            matches_mask = mask.ravel().tolist()
            inliers = sum(matches_mask)
            
            if inliers < min_matches:
                continue
            
            # Get template corners
            h, w = tmpl_gray.shape
            pts = np.float32([[0, 0], [0, h-1], [w-1, h-1], [w-1, 0]]).reshape(-1, 1, 2)
            
            # Transform corners to image space
            dst = cv2.perspectiveTransform(pts, M)
            
            # Compute bounding box from transformed corners
            x_coords = dst[:, 0, 0]
            y_coords = dst[:, 0, 1]
            
            x_min, x_max = int(np.min(x_coords)), int(np.max(x_coords))
            y_min, y_max = int(np.min(y_coords)), int(np.max(y_coords))
            
            # Validate bounding box
            if x_min < 0 or y_min < 0 or x_max > image.shape[1] or y_max > image.shape[0]:
                continue
            if (x_max - x_min) < 10 or (y_max - y_min) < 10:
                continue
            
            detections.append({
                'x': x_min,
                'y': y_min,
                'w': x_max - x_min,
                'h': y_max - y_min,
                'score': inliers / len(good_matches),  # Inlier ratio as score
                'source': 'orb',
                'template_id': template_id,
                'inliers': inliers,
                'matches': len(good_matches)
            })
            
            logger.debug(f"ORB match: {template_id} with {inliers} inliers")
        
        except Exception as e:
            logger.debug(f"ORB matching error for {tmpl_dict['id']}: {e}")
    
    logger.debug(f"ORB matching found {len(detections)} detections")
    return detections


# ============================================================================
# OCR KEYWORD DETECTION
# ============================================================================

def detect_ocr(image: np.ndarray,
               keywords: List[str] = None,
               reader: Optional[Any] = None) -> List[Dict[str, Any]]:
    """
    Detect trademark/copyright keywords using EasyOCR.
    
    Args:
        image: Input BGR image
        keywords: List of keywords to search for
        reader: EasyOCR reader instance (optional, will create if None)
    
    Returns:
        List of detection dictionaries for text regions containing keywords
    """
    if not HAS_EASYOCR:
        logger.debug("EasyOCR not available, skipping OCR detection")
        return []
    
    if keywords is None:
        keywords = OCR_KEYWORDS
    
    detections = []
    
    try:
        # Initialize reader if not provided
        if reader is None:
            reader = easyocr.Reader(['en'], gpu=False, verbose=False)
        
        # Convert to RGB for EasyOCR
        image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        
        # Optionally downscale for speed (max dimension 1500px)
        h, w = image_rgb.shape[:2]
        scale = 1.0
        if max(h, w) > 1500:
            scale = 1500 / max(h, w)
            new_w, new_h = int(w * scale), int(h * scale)
            image_rgb = cv2.resize(image_rgb, (new_w, new_h))
        
        # Run OCR
        results = reader.readtext(image_rgb)
        
        # Filter results for keywords
        for (bbox, text, conf) in results:
            text_lower = text.lower()
            
            # Check if any keyword is in the detected text
            match_found = False
            for keyword in keywords:
                if keyword.lower() in text_lower:
                    match_found = True
                    break
            
            if not match_found:
                continue
            
            # Extract bounding box coordinates
            # bbox is list of 4 corner points: [[x1,y1], [x2,y2], [x3,y3], [x4,y4]]
            xs = [pt[0] for pt in bbox]
            ys = [pt[1] for pt in bbox]
            
            x_min, x_max = int(min(xs) / scale), int(max(xs) / scale)
            y_min, y_max = int(min(ys) / scale), int(max(ys) / scale)
            
            detections.append({
                'x': x_min,
                'y': y_min,
                'w': x_max - x_min,
                'h': y_max - y_min,
                'score': conf,
                'source': 'ocr',
                'template_id': f"ocr_{text[:20]}",
                'text': text
            })
            
            logger.debug(f"OCR keyword match: '{text}' (conf={conf:.2f})")
    
    except Exception as e:
        logger.error(f"OCR detection error: {e}")
    
    logger.debug(f"OCR detection found {len(detections)} keyword matches")
    return detections


# ============================================================================
# IMAGE PROCESSING
# ============================================================================

def apply_detections(image: np.ndarray, 
                     confidence_threshold: float = 0.5) -> List[Dict[str, Any]]:
    """
    Detect faces using OpenCV's DNN-based face detector (more accurate).
    Uses pre-trained deep learning model for better accuracy.
    Tests multiple rotations to catch rotated faces.
    
    Args:
        image: Input BGR image
        confidence_threshold: Minimum confidence for detection
    
    Returns:
        List of detection dictionaries for faces
    """
    all_detections = []
    
    try:
        # Load DNN face detector model
        # Using pre-trained Caffe model from OpenCV
        model_file = "res10_300x300_ssd_iter_140000.caffemodel"
        config_file = "deploy.prototxt"
        
        # Try to find the model files in common locations
        model_paths = [
            model_file,
            f"./models/{model_file}",
            os.path.join(cv2.data.haarcascades, "..", model_file)
        ]
        
        config_paths = [
            config_file,
            f"./models/{config_file}",
            os.path.join(cv2.data.haarcascades, "..", config_file)
        ]
        
        model_found = None
        config_found = None
        
        for mp in model_paths:
            if os.path.exists(mp):
                model_found = mp
                break
        
        for cp in config_paths:
            if os.path.exists(cp):
                config_found = cp
                break
        
        # If models not found, fall back to Haar cascade
        if model_found is None or config_found is None:
            logger.debug("DNN face detection models not found, using Haar cascades")
            return []
        
        # Load the DNN model
        net = cv2.dnn.readNetFromCaffe(config_found, model_found)
        
        # Test multiple rotations to catch rotated faces
        rotation_angles = [0, 90, 180, 270]
        h_orig, w_orig = image.shape[:2]
        
        for angle in rotation_angles:
            # Rotate image if needed
            if angle == 0:
                rotated = image
            elif angle == 90:
                rotated = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
            elif angle == 180:
                rotated = cv2.rotate(image, cv2.ROTATE_180)
            elif angle == 270:
                rotated = cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
            
            # Prepare image for DNN
            h, w = rotated.shape[:2]
            blob = cv2.dnn.blobFromImage(cv2.resize(rotated, (300, 300)), 1.0,
                                          (300, 300), (104.0, 177.0, 123.0))
            
            # Detect faces
            net.setInput(blob)
            dnn_detections = net.forward()
            
            # Process detections
            for i in range(dnn_detections.shape[2]):
                confidence = dnn_detections[0, 0, i, 2]
                
                if confidence > confidence_threshold:
                    # Get bounding box in rotated image
                    box = dnn_detections[0, 0, i, 3:7] * np.array([w, h, w, h])
                    (x1, y1, x2, y2) = box.astype("int")
                    
                    # Ensure box is within image bounds
                    x1, y1 = max(0, x1), max(0, y1)
                    x2, y2 = min(w, x2), min(h, y2)
                    
                    box_w = x2 - x1
                    box_h = y2 - y1
                    
                    # Transform coordinates back to original orientation
                    if angle == 0:
                        final_x, final_y = x1, y1
                        final_w, final_h = box_w, box_h
                    elif angle == 90:
                        # Rotated 90 CW: x' = h - y2, y' = x1
                        final_x = h - y2
                        final_y = x1
                        final_w, final_h = box_h, box_w
                    elif angle == 180:
                        # Rotated 180: x' = w - x2, y' = h - y2
                        final_x = w - x2
                        final_y = h - y2
                        final_w, final_h = box_w, box_h
                    elif angle == 270:
                        # Rotated 270 CW (90 CCW): x' = y1, y' = w - x2
                        final_x = y1
                        final_y = w - x2
                        final_w, final_h = box_h, box_w
                    
                    all_detections.append({
                        'x': int(final_x),
                        'y': int(final_y),
                        'w': int(final_w),
                        'h': int(final_h),
                        'score': float(confidence),
                        'source': f'face_dnn_{angle}deg',
                        'template_id': 'face_dnn'
                    })
            
            logger.debug(f"DNN at {angle}° found {len([d for d in all_detections if f'{angle}deg' in d['source']])} faces")
        
        logger.debug(f"DNN face detection (all rotations) found {len(all_detections)} total faces")
        
    except Exception as e:
        logger.debug(f"DNN face detection error: {e}, falling back to Haar")
        return []
    
    return all_detections


def detect_faces_haar(image: np.ndarray,
                      scale_factor: float = 1.2,
                      min_neighbors: int = 5,
                      min_size: Tuple[int, int] = (30, 30)) -> List[Dict[str, Any]]:
    """
    Detect faces using Haar cascades (fallback method).
    More conservative parameters to reduce false positives.
    
    Args:
        image: Input BGR image
        scale_factor: Parameter for detectMultiScale
        min_neighbors: Parameter for detectMultiScale  
        min_size: Minimum face size
    
    Returns:
        List of detection dictionaries for faces
    """
    detections = []
    
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        
        # Use only the most reliable cascade with stricter parameters
        cascade_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
        face_cascade = cv2.CascadeClassifier(cascade_path)
        
        if face_cascade.empty():
            logger.warning("Failed to load Haar cascade for face detection")
            return detections
        
        # Detect with stricter parameters to reduce false positives
        faces = face_cascade.detectMultiScale(
            gray,
            scaleFactor=scale_factor,
            minNeighbors=min_neighbors,
            minSize=min_size,
            flags=cv2.CASCADE_SCALE_IMAGE
        )
        
        for (x, y, w, h) in faces:
            # Additional validation: check aspect ratio (faces are roughly square)
            aspect_ratio = w / h if h > 0 else 0
            if 0.7 <= aspect_ratio <= 1.3:  # Accept only roughly square regions
                detections.append({
                    'x': int(x),
                    'y': int(y),
                    'w': int(w),
                    'h': int(h),
                    'score': 1.0,
                    'source': 'face_haar',
                    'template_id': 'face_haar'
                })
        
        logger.debug(f"Haar face detection found {len(detections)} faces")
    
    except Exception as e:
        logger.error(f"Haar face detection error: {e}")
    
    return detections


def detect_faces(image: np.ndarray,
                 scale_factor: float = 1.1,
                 min_neighbors: int = 3,
                 min_size: Tuple[int, int] = (20, 20)) -> List[Dict[str, Any]]:
    """
    Detect human faces in the image.
    Prioritizes DNN-based detection (more accurate) with Haar cascade fallback.
    
    Args:
        image: Input BGR image
        scale_factor: Parameter for Haar detectMultiScale (if used)
        min_neighbors: Parameter for Haar detectMultiScale (if used)
        min_size: Minimum face size
    
    Returns:
        List of detection dictionaries for faces
    """
    # Try DNN-based detection first (more accurate, fewer false positives)
    # Use lower confidence threshold to catch more faces
    detections = detect_faces_dnn(image, confidence_threshold=0.4)
    
    # If DNN fails or finds nothing, fall back to Haar
    if not detections:
        logger.debug("DNN found no faces, trying Haar cascade")
        # Use less strict parameters for Haar fallback
        detections = detect_faces_haar(image, scale_factor=1.15, min_neighbors=4, min_size=min_size)
    
    return detections


# ============================================================================
# REDACTION
# ============================================================================

def redact(image: np.ndarray,
           detections: List[Dict[str, Any]],
           padding: int = 12,
           color: Tuple[int, int, int] = (0, 0, 0)) -> np.ndarray:
    """
    Apply solid redaction rectangles to image.
    
    Args:
        image: Input BGR image
        detections: List of detection dictionaries
        padding: Padding to add around each detection box
        color: Fill color for redaction (default black)
    
    Returns:
        Redacted image
    """
    redacted = image.copy()
    
    for det in detections:
        x = max(0, det['x'] - padding)
        y = max(0, det['y'] - padding)
        x2 = min(image.shape[1], det['x'] + det['w'] + padding)
        y2 = min(image.shape[0], det['y'] + det['h'] + padding)
        
        # Draw filled rectangle (thickness=-1)
        cv2.rectangle(redacted, (x, y), (x2, y2), color, thickness=-1)
    
    return redacted


# ============================================================================
# IMAGE PROCESSING
# ============================================================================

def process_image(image_path: str,
                  output_path: str,
                  templates: List[Dict[str, Any]],
                  args: argparse.Namespace,
                  ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """
    Process a single image file for logo/face detection and redaction.
    
    Args:
        image_path: Path to input image
        output_path: Path for output redacted image
        templates: Logo templates from load_catalog()
        args: CLI arguments namespace
        ocr_reader: EasyOCR reader instance
    
    Returns:
        Dictionary with processing statistics
    """
    start_time = time.time()
    stats = {
        'input': image_path,
        'output': output_path,
        'detections': {'template': 0, 'orb': 0, 'ocr': 0},
        'kept': 0,
        'dropped': 0,
        'time': 0.0,
        'success': False
    }
    
    try:
        # Load image
        image = cv2.imread(image_path)
        if image is None:
            logger.error(f"Failed to load image: {image_path}")
            return stats
        
        logger.info(f"Processing image: {image_path} ({image.shape[1]}x{image.shape[0]})")
        
        all_detections = []
        
        # 1. Template matching
        if templates and args.method in ['template', 'template+orb']:
            template_dets = detect_templates(
                image, templates,
                threshold=args.tmpl_th,
                scales=args.scales,
                rotations=args.rotations
            )
            all_detections.extend(template_dets)
            stats['detections']['template'] = len(template_dets)
        
        # 2. ORB matching (if enabled and templates available)
        if templates and args.method == 'template+orb':
            orb_dets = detect_orb(image, templates)
            all_detections.extend(orb_dets)
            stats['detections']['orb'] = len(orb_dets)
        
        # 3. OCR keyword detection
        if args.ocr:
            ocr_dets = detect_ocr(image, keywords=OCR_KEYWORDS, reader=ocr_reader)
            all_detections.extend(ocr_dets)
            stats['detections']['ocr'] = len(ocr_dets)
        
        # 4. Filter by minimum area
        before_filter = len(all_detections)
        all_detections = [d for d in all_detections if (d['w'] * d['h']) >= args.min_area]
        stats['dropped'] = before_filter - len(all_detections)
        
        # 6. Apply NMS
        final_detections = nms(all_detections, iou_threshold=args.nms_iou)
        stats['kept'] = len(final_detections)
        
        # 7. Redact
        redacted_image = redact(image, final_detections, padding=args.padding)
        
        # 8. Save output
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        cv2.imwrite(output_path, redacted_image)
        
        stats['success'] = True
        stats['time'] = time.time() - start_time
        
        logger.info(f"  → Kept {stats['kept']} detections "
                   f"(template:{stats['detections']['template']}, "
                   f"orb:{stats['detections']['orb']}, "
                   f"ocr:{stats['detections']['ocr']}) "
                   f"in {stats['time']:.2f}s")
    
    except Exception as e:
        logger.error(f"Error processing image {image_path}: {e}", exc_info=True)
        stats['time'] = time.time() - start_time
    
    return stats


# ============================================================================
# PDF PROCESSING
# ============================================================================

def process_pdf(pdf_path: str,
                output_path: str,
                templates: List[Dict[str, Any]],
                args: argparse.Namespace,
                ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """
    Process a PDF file by rasterizing pages, redacting, and rebuilding as rasterized PDF.
    
    Args:
        pdf_path: Path to input PDF
        output_path: Path for output redacted PDF
        templates: Logo templates from load_catalog()
        args: CLI arguments namespace
        ocr_reader: EasyOCR reader instance
    
    Returns:
        Dictionary with processing statistics
    """
    if not HAS_PDF2IMAGE:
        logger.error("pdf2image not installed. Cannot process PDF files.")
        return {'success': False, 'input': pdf_path}
    
    start_time = time.time()
    stats = {
        'input': pdf_path,
        'output': output_path,
        'pages': 0,
        'total_detections': {'template': 0, 'orb': 0, 'ocr': 0, 'face': 0},
        'total_kept': 0,
        'total_dropped': 0,
        'time': 0.0,
        'success': False
    }
    
    try:
        logger.info(f"Processing PDF: {pdf_path} at {args.dpi} DPI")
        
        # Convert PDF to images
        poppler_path = getattr(args, 'poppler_path', None)
        kwargs = {'dpi': args.dpi}
        if poppler_path:
            kwargs['poppler_path'] = poppler_path
        
        pages = convert_from_path(pdf_path, **kwargs)
        stats['pages'] = len(pages)
        
        logger.info(f"  Converted {len(pages)} pages to images")
        
        redacted_pages = []
        
        for page_num, page_img in enumerate(pages, 1):
            logger.info(f"  Processing page {page_num}/{len(pages)}")
            
            # Convert PIL to OpenCV format
            page_np = np.array(page_img)
            page_bgr = cv2.cvtColor(page_np, cv2.COLOR_RGB2BGR)
            
            all_detections = []
            
            # Template matching
            if templates and args.method in ['template', 'template+orb']:
                template_dets = detect_templates(
                    page_bgr, templates,
                    threshold=args.tmpl_th,
                    scales=args.scales,
                    rotations=args.rotations
                )
                all_detections.extend(template_dets)
                stats['total_detections']['template'] += len(template_dets)
            
            # ORB matching
            if templates and args.method == 'template+orb':
                orb_dets = detect_orb(page_bgr, templates)
                all_detections.extend(orb_dets)
                stats['total_detections']['orb'] += len(orb_dets)
            
            # OCR
            if args.ocr:
                ocr_dets = detect_ocr(page_bgr, keywords=OCR_KEYWORDS, reader=ocr_reader)
                all_detections.extend(ocr_dets)
                stats['total_detections']['ocr'] += len(ocr_dets)
            
            # Filter and NMS
            before_filter = len(all_detections)
            all_detections = [d for d in all_detections if (d['w'] * d['h']) >= args.min_area]
            stats['total_dropped'] += before_filter - len(all_detections)
            
            final_detections = nms(all_detections, iou_threshold=args.nms_iou)
            stats['total_kept'] += len(final_detections)
            
            logger.info(f"    → Found {len(final_detections)} detections on page {page_num}")
            
            # Redact
            redacted_bgr = redact(page_bgr, final_detections, padding=args.padding)
            
            # Convert back to PIL
            redacted_rgb = cv2.cvtColor(redacted_bgr, cv2.COLOR_BGR2RGB)
            redacted_pil = Image.fromarray(redacted_rgb)
            redacted_pages.append(redacted_pil)
        
        # Save as multi-page PDF
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        
        if redacted_pages:
            redacted_pages[0].save(
                output_path,
                save_all=True,
                append_images=redacted_pages[1:] if len(redacted_pages) > 1 else [],
                format='PDF'
            )
            stats['success'] = True
        
        stats['time'] = time.time() - start_time
        
        logger.info(f"  → Total kept {stats['total_kept']} detections across {stats['pages']} pages "
                   f"(template:{stats['total_detections']['template']}, "
                   f"orb:{stats['total_detections']['orb']}, "
                   f"ocr:{stats['total_detections']['ocr']}, "
                   f"face:{stats['total_detections']['face']}) "
                   f"in {stats['time']:.2f}s")
    
    except Exception as e:
        logger.error(f"Error processing PDF {pdf_path}: {e}", exc_info=True)
        stats['time'] = time.time() - start_time
    
    return stats


# ============================================================================
# DOCUMENT PROCESSING (DOCX, XLSX, PPTX)
# ============================================================================

def process_docx(doc_path: str,
                 output_path: str,
                 templates: List[Dict[str, Any]],
                 args: argparse.Namespace,
                 ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """Process DOCX by extracting, redacting, and replacing images."""
    if not HAS_DOCX:
        logger.error("python-docx not installed. Install: pip install python-docx")
        return {'input': doc_path, 'output': output_path, 'success': False}
    
    start_time = time.time()
    stats = {
        'input': doc_path,
        'output': output_path,
        'images_processed': 0,
        'images_redacted': 0,
        'time': 0.0,
        'success': False
    }
    
    try:
        logger.info(f"Processing DOCX: {doc_path}")
        doc = Document(doc_path)
        
        # Process inline shapes (images)
        for rel in doc.part.rels.values():
            if "image" in rel.target_ref:
                try:
                    image_part = rel.target_part
                    image_bytes = image_part.blob
                    
                    # Convert to OpenCV format
                    nparr = np.frombuffer(image_bytes, np.uint8)
                    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    
                    if img is None:
                        continue
                    
                    stats['images_processed'] += 1
                    
                    # Run detection and redaction
                    all_detections = []
                    
                    if templates and args.method in ['template', 'template+orb']:
                        template_dets = detect_templates(img, templates, args.tmpl_th, args.scales, args.rotations)
                        all_detections.extend(template_dets)
                    
                    if templates and args.method == 'template+orb':
                        orb_dets = detect_orb(img, templates)
                        all_detections.extend(orb_dets)
                    
                    if args.ocr:
                        ocr_dets = detect_ocr(img, reader=ocr_reader)
                        all_detections.extend(ocr_dets)
                    
                    # Filter and NMS
                    all_detections = [d for d in all_detections if (d['w'] * d['h']) >= args.min_area]
                    final_detections = nms(all_detections, iou_threshold=args.nms_iou)
                    
                    if final_detections:
                        stats['images_redacted'] += 1
                        redacted_img = redact(img, final_detections, padding=args.padding)
                        
                        # Encode back to bytes
                        _, buffer = cv2.imencode('.png', redacted_img)
                        image_part._blob = buffer.tobytes()
                        
                        logger.info(f"  → Redacted {len(final_detections)} regions in image")
                
                except Exception as e:
                    logger.error(f"  Error processing image in DOCX: {e}")
        
        # Save document
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        doc.save(output_path)
        
        stats['success'] = True
        stats['time'] = time.time() - start_time
        logger.info(f"  → Processed {stats['images_processed']} images, redacted {stats['images_redacted']} in {stats['time']:.2f}s")
    
    except Exception as e:
        logger.error(f"Error processing DOCX {doc_path}: {e}", exc_info=True)
        stats['time'] = time.time() - start_time
    
    return stats


def process_xlsx(doc_path: str,
                 output_path: str,
                 templates: List[Dict[str, Any]],
                 args: argparse.Namespace,
                 ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """Process XLSX by extracting, redacting, and replacing images."""
    if not HAS_OPENPYXL:
        logger.error("openpyxl not installed. Install: pip install openpyxl")
        return {'input': doc_path, 'output': output_path, 'success': False}
    
    start_time = time.time()
    stats = {
        'input': doc_path,
        'output': output_path,
        'images_processed': 0,
        'images_redacted': 0,
        'time': 0.0,
        'success': False
    }
    
    try:
        logger.info(f"Processing XLSX: {doc_path}")
        wb = load_workbook(doc_path)
        
        for sheet in wb.worksheets:
            if not hasattr(sheet, '_images') or not sheet._images:
                continue
            
            for img_obj in sheet._images:
                try:
                    # Get image data
                    image_data = img_obj._data()
                    
                    # Convert to OpenCV format
                    nparr = np.frombuffer(image_data, np.uint8)
                    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    
                    if img is None:
                        continue
                    
                    stats['images_processed'] += 1
                    
                    # Run detection and redaction
                    all_detections = []
                    
                    if templates and args.method in ['template', 'template+orb']:
                        template_dets = detect_templates(img, templates, args.tmpl_th, args.scales, args.rotations)
                        all_detections.extend(template_dets)
                    
                    if templates and args.method == 'template+orb':
                        orb_dets = detect_orb(img, templates)
                        all_detections.extend(orb_dets)
                    
                    if args.ocr:
                        ocr_dets = detect_ocr(img, reader=ocr_reader)
                        all_detections.extend(ocr_dets)
                    
                    # Filter and NMS
                    all_detections = [d for d in all_detections if (d['w'] * d['h']) >= args.min_area]
                    final_detections = nms(all_detections, iou_threshold=args.nms_iou)
                    
                    if final_detections:
                        stats['images_redacted'] += 1
                        redacted_img = redact(img, final_detections, padding=args.padding)
                        
                        # Create new image from redacted data
                        _, buffer = cv2.imencode('.png', redacted_img)
                        new_img = XLImage(io.BytesIO(buffer.tobytes()))
                        
                        # Replace image (preserve position and size)
                        new_img.anchor = img_obj.anchor
                        new_img.width = img_obj.width
                        new_img.height = img_obj.height
                        
                        # Remove old and add new
                        sheet._images.remove(img_obj)
                        sheet.add_image(new_img)
                        
                        logger.info(f"  → Redacted {len(final_detections)} regions in image")
                
                except Exception as e:
                    logger.error(f"  Error processing image in XLSX: {e}")
        
        # Save workbook
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        wb.save(output_path)
        
        stats['success'] = True
        stats['time'] = time.time() - start_time
        logger.info(f"  → Processed {stats['images_processed']} images, redacted {stats['images_redacted']} in {stats['time']:.2f}s")
    
    except Exception as e:
        logger.error(f"Error processing XLSX {doc_path}: {e}", exc_info=True)
        stats['time'] = time.time() - start_time
    
    return stats


def process_pptx(doc_path: str,
                 output_path: str,
                 templates: List[Dict[str, Any]],
                 args: argparse.Namespace,
                 ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """Process PPTX by extracting, redacting, and replacing images."""
    if not HAS_PPTX:
        logger.error("python-pptx not installed. Install: pip install python-pptx")
        return {'input': doc_path, 'output': output_path, 'success': False}
    
    start_time = time.time()
    stats = {
        'input': doc_path,
        'output': output_path,
        'images_processed': 0,
        'images_redacted': 0,
        'time': 0.0,
        'success': False
    }
    
    try:
        logger.info(f"Processing PPTX: {doc_path}")
        prs = Presentation(doc_path)
        
        images_to_replace = []  # Store images that need replacement
        
        for slide_num, slide in enumerate(prs.slides, 1):
            slide_modified = False
            for shape_idx, shape in enumerate(list(slide.shapes)):
                if shape.shape_type == 13:  # Picture shape type
                    try:
                        # Get image data
                        image = shape.image
                        image_bytes = image.blob
                        
                        # Convert to OpenCV format
                        nparr = np.frombuffer(image_bytes, np.uint8)
                        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                        
                        if img is None:
                            logger.debug(f"  Slide {slide_num}, shape {shape_idx}: Could not decode image")
                            continue
                        
                        stats['images_processed'] += 1
                        logger.debug(f"  Slide {slide_num}, shape {shape_idx}: Processing image {img.shape}")
                        
                        # Run detection and redaction
                        all_detections = []
                        
                        # Use lower threshold and extended scales for PPTX images
                        # (often have different quality/compression than regular images)
                        # Threshold 0.60 balances detection of real logos vs false positives
                        pptx_threshold = 0.60
                        pptx_scales = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3]  # Extended scale range as list
                        
                        if templates and args.method in ['template', 'template+orb']:
                            template_dets = detect_templates(img, templates, pptx_threshold, pptx_scales, args.rotations)
                            all_detections.extend(template_dets)
                            logger.debug(f"    Template detections: {len(template_dets)} (threshold: {pptx_threshold})")
                        
                        if templates and args.method == 'template+orb':
                            orb_dets = detect_orb(img, templates)
                            all_detections.extend(orb_dets)
                            logger.debug(f"    ORB detections: {len(orb_dets)}")
                        
                        if args.ocr:
                            ocr_dets = detect_ocr(img, reader=ocr_reader)
                            all_detections.extend(ocr_dets)
                            logger.debug(f"    OCR detections: {len(ocr_dets)}")
                        
                        # Filter and NMS
                        before_filter = len(all_detections)
                        all_detections = [d for d in all_detections if (d['w'] * d['h']) >= args.min_area]
                        logger.debug(f"    After area filter: {len(all_detections)} (removed {before_filter - len(all_detections)})")
                        
                        final_detections = nms(all_detections, iou_threshold=args.nms_iou)
                        logger.debug(f"    After NMS: {len(final_detections)}")
                        
                        # ALWAYS replace the image (even if no detections) to ensure it's in the output
                        # This fixes the issue where images disappear
                        if len(all_detections) > 0:  # If we found anything (before NMS)
                            redacted_img = redact(img, final_detections, padding=args.padding)
                            stats['images_redacted'] += 1
                            logger.info(f"  → Slide {slide_num}: Redacted {len(final_detections)} regions")
                        else:
                            redacted_img = img  # Keep original if no detections
                        
                        # Encode to PNG
                        _, buffer = cv2.imencode('.png', redacted_img)
                        image_stream = io.BytesIO(buffer.tobytes())
                        
                        # Store for replacement
                        left, top, width, height = shape.left, shape.top, shape.width, shape.height
                        images_to_replace.append({
                            'slide': slide,
                            'shape': shape,
                            'image_stream': image_stream,
                            'left': left,
                            'top': top,
                            'width': width,
                            'height': height,
                            'slide_num': slide_num
                        })
                        slide_modified = True
                    
                    except Exception as e:
                        logger.error(f"  Error processing image in slide {slide_num}: {e}", exc_info=True)
        
        # Now replace all images
        for replacement in images_to_replace:
            try:
                slide = replacement['slide']
                shape = replacement['shape']
                
                # Remove old shape
                sp_tree = slide.shapes._spTree
                sp_tree.remove(shape._element)
                
                # Add new picture
                slide.shapes.add_picture(
                    replacement['image_stream'],
                    replacement['left'],
                    replacement['top'],
                    replacement['width'],
                    replacement['height']
                )
                logger.debug(f"  Replaced image in slide {replacement['slide_num']}")
            except Exception as e:
                logger.error(f"  Error replacing image in slide {replacement['slide_num']}: {e}", exc_info=True)
        
        # Save presentation
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        prs.save(output_path)
        
        stats['success'] = True
        stats['time'] = time.time() - start_time
        logger.info(f"  → Processed {stats['images_processed']} images, redacted {stats['images_redacted']} in {stats['time']:.2f}s")
    
    except Exception as e:
        logger.error(f"Error processing PPTX {doc_path}: {e}", exc_info=True)
        stats['time'] = time.time() - start_time
    
    return stats


def process_document(doc_path: str,
                     output_path: str,
                     templates: List[Dict[str, Any]],
                     args: argparse.Namespace,
                     ocr_reader: Optional[Any] = None) -> Dict[str, Any]:
    """
    Route to appropriate document processor based on file extension.
    """
    ext = Path(doc_path).suffix.lower()
    
    if ext == '.docx':
        return process_docx(doc_path, output_path, templates, args, ocr_reader)
    elif ext == '.xlsx':
        return process_xlsx(doc_path, output_path, templates, args, ocr_reader)
    elif ext == '.pptx':
        return process_pptx(doc_path, output_path, templates, args, ocr_reader)
    else:
        logger.warning(f"Unsupported document format: {ext}")
        return {
            'input': doc_path,
            'output': output_path,
            'success': False,
            'message': f'Unsupported format: {ext}'
        }


# ============================================================================
# MAIN ENTRY POINT
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='High-precision logo and face redaction with template matching',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python redact_catalog_mvp.py -f document.pdf
  python redact_catalog_mvp.py -d ./docs --recursive --faces
  python redact_catalog_mvp.py -f image.jpg --method template --tmpl-th 0.8
        """
    )
    
    # Input/Output
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument('-f', '--file', help='Single file to process')
    input_group.add_argument('-d', '--dir', help='Directory to process')
    parser.add_argument('-r', '--recursive', action='store_true',
                       help='Recursively process subdirectories')
    parser.add_argument('--outdir', default='masked_output',
                       help='Output directory (default: masked_output)')
    parser.add_argument('--suffix', default='_masked',
                       help='Suffix for output files (default: _masked)')
    
    # PDF options
    parser.add_argument('--dpi', type=int, default=200,
                       help='DPI for PDF rasterization (default: 200)')
    parser.add_argument('--poppler-path', default=None,
                       help='Path to Poppler binaries (Windows)')
    
    # Detection options
    parser.add_argument('--ocr', action='store_true',
                       help='Enable OCR keyword detection')
    parser.add_argument('--method', choices=['template', 'template+orb'],
                       default='template+orb',
                       help='Detection method (default: template+orb)')
    
    # Template matching parameters
    parser.add_argument('--tmpl-th', type=float, default=0.85,
                       help='Template matching threshold (default: 0.85)')
    parser.add_argument('--scales', type=str, default='0.5,0.75,1.0,1.25',
                       help='Scale factors for template matching (comma-separated)')
    parser.add_argument('--rotations', type=str, default='0,15,-15',
                       help='Rotation angles in degrees (comma-separated)')
    
    # Post-processing
    parser.add_argument('--nms-iou', type=float, default=0.3,
                       help='IoU threshold for NMS (default: 0.3)')
    parser.add_argument('--min-area', type=int, default=200,
                       help='Minimum detection area in pixels (default: 200)')
    parser.add_argument('--padding', type=int, default=12,
                       help='Padding around detections in pixels (default: 12)')
    
    # Catalog
    parser.add_argument('--logos-dir', default='./logos',
                       help='Directory containing logo templates (default: ./logos)')
    
    # Logging
    parser.add_argument('--verbose', action='store_true',
                       help='Enable verbose logging')
    
    args = parser.parse_args()
    
    # Configure logging level
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    
    # Parse scale and rotation lists
    try:
        args.scales = [float(s.strip()) for s in args.scales.split(',')]
        args.rotations = [float(r.strip()) for r in args.rotations.split(',')]
    except ValueError as e:
        logger.error(f"Invalid scale or rotation values: {e}")
        sys.exit(1)
    
    # Load logo catalog
    templates = load_catalog(args.logos_dir)
    if not templates and not args.faces and not args.ocr:
        logger.error("No templates loaded and no face/OCR detection enabled. Nothing to do!")
        sys.exit(1)
    
    # Initialize OCR reader if needed
    ocr_reader = None
    if args.ocr:
        if not HAS_EASYOCR:
            logger.error("--ocr requires easyocr: pip install easyocr")
            sys.exit(1)
        logger.info("Initializing EasyOCR reader...")
        ocr_reader = easyocr.Reader(['en'], gpu=False, verbose=False)
    
    # Collect files to process
    files_to_process = []
    
    if args.file:
        if not os.path.exists(args.file):
            logger.error(f"File not found: {args.file}")
            sys.exit(1)
        files_to_process.append(args.file)
    
    elif args.dir:
        if not os.path.isdir(args.dir):
            logger.error(f"Directory not found: {args.dir}")
            sys.exit(1)
        
        if args.recursive:
            for root, dirs, files in os.walk(args.dir):
                for filename in files:
                    if Path(filename).suffix.lower() in SUPPORTED_FORMATS:
                        files_to_process.append(os.path.join(root, filename))
        else:
            for filename in os.listdir(args.dir):
                # Skip Office temporary/lock files (start with ~$)
                if filename.startswith('~$'):
                    continue
                filepath = os.path.join(args.dir, filename)
                if os.path.isfile(filepath) and Path(filename).suffix.lower() in SUPPORTED_FORMATS:
                    files_to_process.append(filepath)
    
    if not files_to_process:
        logger.warning("No supported files found to process")
        sys.exit(0)
    
    logger.info(f"Found {len(files_to_process)} file(s) to process")
    
    # Process files
    all_stats = []
    
    for file_path in files_to_process:
        # Generate output path
        file_path_obj = Path(file_path)
        stem = file_path_obj.stem
        suffix = file_path_obj.suffix
        
        output_filename = f"{stem}{args.suffix}{suffix}"
        output_path = os.path.join(args.outdir, output_filename)
        
        # Process based on file type
        if suffix.lower() in SUPPORTED_IMAGE_FORMATS:
            stats = process_image(file_path, output_path, templates, args, ocr_reader)
        elif suffix.lower() == '.pdf':
            stats = process_pdf(file_path, output_path, templates, args, ocr_reader)
        elif suffix.lower() in {'.docx', '.xlsx', '.pptx'}:
            stats = process_document(file_path, output_path, templates, args, ocr_reader)
        else:
            logger.warning(f"Unsupported file type: {file_path}")
            continue
        
        all_stats.append(stats)
    
    # Summary
    logger.info("\n" + "="*70)
    logger.info("PROCESSING SUMMARY")
    logger.info("="*70)
    
    successful = sum(1 for s in all_stats if s.get('success', False))
    failed = len(all_stats) - successful
    total_time = sum(s.get('time', 0) for s in all_stats)
    
    logger.info(f"Total files processed: {len(all_stats)}")
    logger.info(f"Successful: {successful}")
    logger.info(f"Failed: {failed}")
    logger.info(f"Total time: {total_time:.2f}s")
    logger.info("="*70)
    
    # Detailed per-file stats
    for stats in all_stats:
        if stats.get('success'):
            logger.info(f"\n{stats['input']} → {stats.get('output', 'N/A')}")
            if 'kept' in stats:  # Image stats
                logger.info(f"  Detections kept: {stats['kept']}")
            elif 'total_kept' in stats:  # PDF stats
                logger.info(f"  Pages: {stats['pages']}, Total detections: {stats['total_kept']}")


if __name__ == '__main__':
    main()
