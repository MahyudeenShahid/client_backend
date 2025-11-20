"""
Chart Line Extraction Module

This module provides a class to extract and process line charts from images,
converting them into coordinate data and determining trend direction.
"""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d


class ChartLineDetector:
    """
    A detector for extracting line charts from images and determining trend direction.
    
    Args:
        window_size: Smoothing window size (default: 5)
        slope_threshold: Minimum slope to consider "steep" (default: 0.1)
        target_spacing: Target x-spacing for dense sections (default: 0.2)
        color_threshold: Minimum RGB channel difference for colored lines (default: 30)
        saturation_threshold: Minimum saturation for colored pixels (default: 20)
        gray_tolerance: Maximum RGB channel difference for grayscale detection (default: 15)
    """
    
    def __init__(
        self,
        window_size=5,
        slope_threshold=0.1,
        target_spacing=0.2,
        color_threshold=30,
        saturation_threshold=20,
        gray_tolerance=15
    ):
        self.window_size = window_size
        self.slope_threshold = slope_threshold
        self.target_spacing = target_spacing
        self.color_threshold = color_threshold
        self.saturation_threshold = saturation_threshold
        self.gray_tolerance = gray_tolerance
    
    def __call__(self, image_path):
        """
        Process a chart image and determine the trend direction.
        
        Args:
            image_path: Path to the chart image file
            
        Returns:
            str: Trend direction - "up", "down", or "none"
        """
        try:
            # Extract and process the chart line
            points = self._extract_chart_line(image_path)
            cleaned = self._clean_and_smooth_points(points)
            densified = self._densify_steep_sections(cleaned)
            normalized = self._normalize_points(densified)
            change_point = self._last_y_direction_change(normalized)
            
            # Determine trend direction
            if change_point is not None:
                end_y = normalized[-1, 1]
                is_going_up = end_y < change_point[1]
                return "up" if is_going_up else "down"
            else:
                return "none"
                
        except Exception as e:
            print(f"Error processing {image_path}: {e}")
            return "none"
    
    def _clean_background_keep_colored_lines(self, img):
        """
        Remove grayscale pixels (including black/white lines) while preserving colored lines.
        
        Args:
            img: BGR image array from cv2.imread
            
        Returns:
            Cleaned BGR image with uniform background (white or black)
        """
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        
        b = img[:, :, 0].astype(np.float32)
        g = img[:, :, 1].astype(np.float32)
        r = img[:, :, 2].astype(np.float32)
        saturation = hsv[:, :, 1]
        
        # Calculate color spread between RGB channels
        channel_max = np.maximum(np.maximum(r, g), b)
        channel_min = np.minimum(np.minimum(r, g), b)
        color_spread = channel_max - channel_min
        
        # Check if RGB channels are similar (grayscale detection)
        diff_rg = np.abs(r - g)
        diff_gb = np.abs(g - b)
        diff_rb = np.abs(r - b)
        
        is_grayscale = (diff_rg < self.gray_tolerance) & (diff_gb < self.gray_tolerance) & (diff_rb < self.gray_tolerance)
        is_colored = (~is_grayscale) & ((color_spread > self.color_threshold) | (saturation > self.saturation_threshold))
        is_background = ~is_colored
        
        # Determine background color (white or black)
        background_pixels = img[is_background]
        if len(background_pixels) > 0:
            avg_brightness = np.mean(background_pixels)
            bg_color = 255 if avg_brightness > 127 else 0
        else:
            avg_brightness = np.mean(img)
            bg_color = 255 if avg_brightness > 127 else 0
        
        cleaned = img.copy()
        cleaned[is_background] = bg_color
        
        return cleaned
    
    def _extract_via_skeleton(self, edges):
        """
        Extract line coordinates using skeletonization (handles steep sections well).
        
        Args:
            edges: Binary edge image from Canny detection
            
        Returns:
            Array of (x, y) coordinates sorted by x-coordinate
        """
        # Prefer OpenCV ximgproc thinning when available (needs opencv-contrib)
        try:
            thinning = getattr(cv2, 'ximgproc', None)
            if thinning is not None and hasattr(thinning, 'thinning'):
                skeleton = thinning.thinning(edges)
                points = np.column_stack(np.where(skeleton > 0))
                points = points[:, [1, 0]]  # Convert (row, col) to (x, y)
                points = points[points[:, 0].argsort()]  # Sort by x
                return points
        except Exception:
            # Fall through to contour-based fallback
            pass

        # Fallback: extract contours from edges and return concatenated points
        contours, _ = cv2.findContours(edges.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if len(contours) == 0:
            return np.empty((0, 2), dtype=np.int32)

        pts_list = []
        for cnt in contours:
            if cnt is None or len(cnt) == 0:
                continue
            cnt_pts = cnt.reshape(-1, 2)
            pts_list.append(cnt_pts)

        if not pts_list:
            return np.empty((0, 2), dtype=np.int32)

        points = np.vstack(pts_list)
        # Ensure shape (N,2) and sort by x-coordinate
        points = points.astype(np.int32)
        points = points[points[:, 0].argsort()]
        return points
    
    def _extract_chart_line(self, image_path):
        """
        Extract line chart coordinates from an image.
        
        Args:
            image_path: Path to the chart image file
            
        Returns:
            Array of (x, y) coordinates representing the chart line
            
        Raises:
            ValueError: If image cannot be read
        """
        img = cv2.imread(image_path)
        if img is None:
            raise ValueError(f"Could not read image from {image_path}")
        
        # Remove grayscale elements (grid lines, axes, etc.)
        cleaned = self._clean_background_keep_colored_lines(img)
        
        # Prepare for edge detection
        gray = cv2.cvtColor(cleaned, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        
        # Detect edges
        edges = cv2.Canny(blurred, 50, 150)
        
        # Extract coordinates
        points = self._extract_via_skeleton(edges)
        
        return points
    
    def _clean_and_smooth_points(self, points):
        """
        Remove outliers and smooth the extracted line.
        
        Args:
            points: Array of (x, y) coordinates
            
        Returns:
            Cleaned and smoothed coordinate array
        """
        if len(points) < self.window_size:
            return points
        
        # For each x-coordinate, take median y-value (removes outliers)
        unique_x = np.unique(points[:, 0])
        cleaned = []
        
        for x in unique_x:
            y_values = points[points[:, 0] == x, 1]
            median_y = np.median(y_values)
            cleaned.append([x, median_y])
        
        cleaned = np.array(cleaned)
        
        # Apply Gaussian smoothing to y-values
        if len(cleaned) > self.window_size:
            cleaned[:, 1] = gaussian_filter1d(cleaned[:, 1], sigma=self.window_size/3)
        
        return cleaned
    
    def _densify_steep_sections(self, points):
        """
        Add interpolated points in steep sections for better representation.
        
        Args:
            points: Array of (x, y) coordinates
            
        Returns:
            Densified coordinate array
        """
        if len(points) < 2:
            return points
        
        result = [points[0]]
        
        for i in range(len(points) - 1):
            p1 = points[i]
            p2 = points[i + 1]
            
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            
            slope = abs(dy / dx) if dx != 0 else float('inf')
            
            # Add intermediate points in steep sections
            if slope > self.slope_threshold and dx > self.target_spacing:
                num_points = int(dx / self.target_spacing)
                for j in range(1, num_points):
                    t = j / num_points
                    x_interp = p1[0] + t * dx
                    y_interp = p1[1] + t * dy
                    result.append([x_interp, y_interp])
            
            result.append(p2)
        
        return np.array(result)
    
    def _normalize_points(self, points, width=100, height=100):
        """
        Normalize coordinates to a standard scale.
        
        Args:
            points: Array of (x, y) coordinates
            width: Target width (default: 100)
            height: Target height (default: 100)
            
        Returns:
            Normalized coordinate array scaled to width × height
        """
        x_min, y_min = points.min(axis=0)
        x_max, y_max = points.max(axis=0)
        
        normalized = points.copy()
        normalized[:, 0] = (points[:, 0] - x_min) / (x_max - x_min) * width
        normalized[:, 1] = (points[:, 1] - y_min) / (y_max - y_min) * height
        
        return normalized
    
    def _last_y_direction_change(self, points):
        """
        Find the last point where the line changes from up to down or vice versa.
        
        Args:
            points: Array of (x, y) coordinates
            
        Returns:
            The (x, y) coordinate of the last direction change, or None if no change detected
        """
        if len(points) < 3:
            return None
        
        y = [p[1] for p in points]
        direction = 0  # 1 = up, -1 = down
        last_change_index = None
        
        for i in range(1, len(y)):
            dy = y[i] - y[i-1]
            new_dir = 1 if dy > 0 else (-1 if dy < 0 else direction)
            if direction and new_dir and new_dir != direction:
                last_change_index = i - 1
            direction = new_dir
        
        if last_change_index is not None:
            return points[last_change_index]
        return None


if __name__ == "__main__":
    import os
    
    image_folder = "./charts"
    
    if not os.path.exists(image_folder):
        print(f"Error: Folder '{image_folder}' not found. Please create it and add chart images.")
        exit(1)
    
    images = [f for f in os.listdir(image_folder) 
              if f.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp'))]
    
    if not images:
        print(f"No images found in '{image_folder}'. Please add .png, .jpg, .jpeg, or .bmp files.")
        exit(1)
    
    # Create detector instance
    detector = ChartLineDetector()
    
    for img_file in images:
        image_path = os.path.join(image_folder, img_file)
        print(f"\nProcessing: {img_file}")
        
        result = detector(image_path)
        
        if result == "up":
            print(f"  📈 Trend: UP after last direction change")
        elif result == "down":
            print(f"  📉 Trend: DOWN after last direction change")
        else:
            print(f"  ⚠️ No direction change detected in the chart")
    
    print("\n" + "="*60)
    print("To install required packages, run:")
    print("pip install opencv-python opencv-contrib-python numpy scipy")