"""
Screenshot Capture Module

This module provides functionality to capture screenshots of specific windows
using their window handles, even when they're not in the foreground.
"""

import win32gui
import win32ui
import win32con
from PIL import Image, ImageGrab
import numpy as np
from ctypes import windll
import os
from datetime import datetime


class ScreenshotCapture:
    """
    A class to capture screenshots of specific windows by their handle.
    """
    
    def __init__(self, output_folder="screenshots"):
        """
        Initialize the screenshot capture.
        
        Args:
            output_folder: Directory to save screenshots (default: "screenshots")
        """
        self.output_folder = output_folder
        os.makedirs(output_folder, exist_ok=True)
        # Fraction of the top of the captured window to crop off (0.0 - 0.5)
        # Useful to remove browser chrome/tabs/address bar from captures.
        self.top_crop_frac = 0.0

    def set_top_crop_frac(self, frac: float):
        """Set fraction of the top to crop from captures.

        Args:
            frac: Float between 0.0 and 0.5 (e.g., 0.08 to crop top 8%)
        """
        try:
            f = float(frac)
        except Exception:
            raise ValueError("top_crop_frac must be a number between 0.0 and 0.5")
        if f < 0.0 or f > 0.5:
            raise ValueError("top_crop_frac must be between 0.0 and 0.5")
        self.top_crop_frac = f
    
    def capture_window(self, hwnd, save_path=None):
        """
        Capture a screenshot of a specific window by its handle.
        
        Args:
            hwnd: Window handle to capture
            save_path: Optional path to save the image. If None, auto-generates filename
            
        Returns:
            PIL.Image: The captured screenshot image, or None if failed
        """
        try:
            # Get window dimensions
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = right - left
            height = bottom - top
            
            # Check if window has valid dimensions
            if width <= 0 or height <= 0:
                print(f"Invalid window dimensions: {width}x{height}")
                return None
            
            # Get window device context
            hwndDC = win32gui.GetWindowDC(hwnd)
            mfcDC = win32ui.CreateDCFromHandle(hwndDC)
            saveDC = mfcDC.CreateCompatibleDC()
            
            # Create bitmap
            saveBitMap = win32ui.CreateBitmap()
            saveBitMap.CreateCompatibleBitmap(mfcDC, width, height)
            saveDC.SelectObject(saveBitMap)
            
            # Capture the window
            result = windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 3)
            
            if result == 0:
                print("PrintWindow failed")
                return None
            
            # Convert to PIL Image
            bmpinfo = saveBitMap.GetInfo()
            bmpstr = saveBitMap.GetBitmapBits(True)
            
            img = Image.frombuffer(
                'RGB',
                (bmpinfo['bmWidth'], bmpinfo['bmHeight']),
                bmpstr, 'raw', 'BGRX', 0, 1
            )
            
            # Clean up
            win32gui.DeleteObject(saveBitMap.GetHandle())
            saveDC.DeleteDC()
            mfcDC.DeleteDC()
            win32gui.ReleaseDC(hwnd, hwndDC)
            
            # Apply top crop if configured
            if self.top_crop_frac and self.top_crop_frac > 0.0:
                h_img = img.height
                # Prefer to compute crop based on the original window rect height
                # to avoid over-cropping when PrintWindow returns a smaller bitmap.
                try:
                    crop_px = int(height * self.top_crop_frac)
                except Exception:
                    crop_px = int(h_img * self.top_crop_frac)

                # Never crop more than the captured image height minus 1 pixel
                if h_img > 1:
                    crop_px = min(crop_px, h_img - 1)
                else:
                    crop_px = 0

                if crop_px > 0 and crop_px < h_img:
                    # diagnostic print to help debug cropping
                    try:
                        print(f"[ScreenshotCapture] Applying top crop: {crop_px}px of {h_img}px (frac={self.top_crop_frac})")
                    except Exception:
                        pass
                    img = img.crop((0, crop_px, img.width, img.height))

            # If the captured image is mostly black (common with some GPU/accelerated
            # or layered windows), try the ImageGrab fallback before returning.
            try:
                import numpy as _np
                gray = _np.array(img.convert('L'))
                mean = float(gray.mean())
                dark_frac = float((gray < 15).sum()) / gray.size
                # Heuristic: mean very low or >90% pixels nearly black
                if mean < 10 or dark_frac > 0.90:
                    try:
                        print(f"[ScreenshotCapture] Captured image appears mostly black (mean={mean:.1f}, dark_frac={dark_frac:.2f}). Trying ImageGrab fallback.")
                    except Exception:
                        pass
                    try:
                        grab = ImageGrab.grab(bbox=(left, top, right, bottom))
                        img = grab.convert('RGB')
                        try:
                            print(f"[ScreenshotCapture] Fallback grab succeeded (after black-detect): {img.width}x{img.height}")
                        except Exception:
                            pass
                    except Exception as e:
                        try:
                            print(f"[ScreenshotCapture] Fallback ImageGrab failed (after black-detect): {e}")
                        except Exception:
                            pass
            except Exception:
                # Non-fatal: if numpy not available or other error, continue
                pass

            # If the captured image is suspiciously small, attempt a fallback capture
            # using ImageGrab (desktop screenshot of the window rectangle).
            # This can help when PrintWindow returns a small bitmap (some apps/minimized windows).
            try:
                MIN_HEIGHT = 64
                if img.height < MIN_HEIGHT or img.height < max(1, int(height * 0.25)):
                    print(f"[ScreenshotCapture] Captured image too small: {img.width}x{img.height}, window rect {width}x{height}. Trying ImageGrab fallback.")
                    try:
                        grab = ImageGrab.grab(bbox=(left, top, right, bottom))
                        img = grab.convert('RGB')
                        print(f"[ScreenshotCapture] Fallback grab succeeded: {img.width}x{img.height}")
                    except Exception as e:
                        print(f"[ScreenshotCapture] Fallback ImageGrab failed: {e}")
            except Exception:
                pass

            # Save if path provided
            if save_path:
                img.save(save_path)
                print(f"Screenshot saved to: {save_path}")
            
            return img
            
        except Exception as e:
            print(f"Error capturing window: {e}")
            return None
    
    def capture_window_auto_save(self, hwnd, prefix="screenshot"):
        """
        Capture window and auto-save with timestamp.
        
        Args:
            hwnd: Window handle to capture
            prefix: Filename prefix (default: "screenshot")
            
        Returns:
            str: Path to saved screenshot, or None if failed
        """
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        filename = f"{prefix}_{timestamp}.png"
        save_path = os.path.join(self.output_folder, filename)
        
        img = self.capture_window(hwnd, save_path)
        return save_path if img else None
    
    def capture_window_to_array(self, hwnd):
        """
        Capture window as numpy array for processing.
        
        Args:
            hwnd: Window handle to capture
            
        Returns:
            numpy.ndarray: Screenshot as BGR numpy array, or None if failed
        """
        img = self.capture_window(hwnd)
        if img:
            # Convert RGB to BGR for OpenCV compatibility
            arr = np.array(img)[:, :, ::-1].copy()
            return arr
        return None
    
    def set_output_folder(self, folder_path):
        """
        Change the output folder for screenshots.
        
        Args:
            folder_path: New output folder path
        """
        self.output_folder = folder_path
        os.makedirs(folder_path, exist_ok=True)
    
    def get_last_screenshot(self):
        """
        Get the path to the most recently saved screenshot.
        
        Returns:
            str: Path to last screenshot, or None if no screenshots exist
        """
        try:
            files = [
                os.path.join(self.output_folder, f) 
                for f in os.listdir(self.output_folder) 
                if f.endswith('.png')
            ]
            if files:
                return max(files, key=os.path.getctime)
            return None
        except:
            return None
    
    def clear_screenshots(self, keep_last_n=0):
        """
        Clear old screenshots from the output folder.
        
        Args:
            keep_last_n: Number of most recent screenshots to keep (default: 0 - delete all)
        """
        try:
            files = [
                os.path.join(self.output_folder, f) 
                for f in os.listdir(self.output_folder) 
                if f.endswith('.png')
            ]
            
            # Sort by creation time
            files.sort(key=os.path.getctime)
            
            # Delete older files
            files_to_delete = files[:-keep_last_n] if keep_last_n > 0 else files
            
            for file_path in files_to_delete:
                try:
                    os.remove(file_path)
                    print(f"Deleted: {file_path}")
                except Exception as e:
                    print(f"Could not delete {file_path}: {e}")
                    
        except Exception as e:
            print(f"Error clearing screenshots: {e}")


if __name__ == "__main__":
    # Test the screenshot capture
    from backend.window_selector import WindowSelector
    
    selector = WindowSelector()
    windows = selector.enumerate_windows()
    
    if windows:
        print("Available windows:")
        for i, (hwnd, title, process) in enumerate(windows[:10]):
            print(f"{i+1}. [{process}] {title}")
        
        choice = input("\nEnter window number to capture (1-10): ")
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(windows):
                hwnd, title, process = windows[idx]
                print(f"\nCapturing: {title}")
                
                capture = ScreenshotCapture()
                img_path = capture.capture_window_auto_save(hwnd, prefix="test")
                
                if img_path:
                    print(f"Success! Screenshot saved.")
                else:
                    print("Failed to capture screenshot.")
        except ValueError:
            print("Invalid input.")
