# Crop Calibration Pattern (`pattern_3840x1080_cropcal.png`)

Purpose: quantify exact left/right horizontal crop in pixels on the stacked 3840x1080 pane from a single glance.

## 1. How to Display (PC1)
1. Confirm PC1 is outputting **3840x1080** at **100% scaling** (no zoom, no fit-to-window margins).
2. Open `patterns/pattern_3840x1080_cropcal.png` fullscreen on PC1:
   - **Windows Photos / IrfanView / browser**: open the PNG, press **F11** (or Fullscreen), and ensure view is **100% / Actual Size** with no toolbar or scrollbar.
3. Confirm the title **`CROPCAL 3840`** and the green center vertical line (`x = 1920`) are visible near the middle of the pane.

## 2. What Is in the Image (3840 x 1080)
- **White 1 px border** inset by 1 px on all four edges (`x = 1`, `x = 3838`, `y = 1`, `y = 1078`).
- **Left edge**: 20 px solid **red** bar (`x = 0..19`).
- **Right edge**: 20 px solid **blue** bar (`x = 3820..3839`).
- **Center**: vertical **green** line at `x = 1920`; thin horizontal gray centerline at `y = 540`.
- **Ruler ticks**: dim gray vertical line every **100 px**, brighter white vertical line every **500 px**.
- **Numbers**: white-on-black x-coordinates (`0, 100, 200, ..., 3800`) staggered in two rows at both **top** and **bottom** (inset near `0` and `3800` so they are never clipped at the image edge).

## 3. What to Report (One Line)
Look at the left and right edges of the pane and report:

```text
left last fully visible label = X, right last = Y, border visible? Y/N (L/R/T/B)
```

Example:
- `left last fully visible label = 200, right last = 3600, border visible? N (L/R missing, T/B visible)`
- `left last fully visible label = 0, right last = 3800, border visible? Y (red & blue bars + white border visible)`

*(Note: "left last fully visible label" means the smallest/leftmost number you can still read completely; "right last" means the largest/rightmost number you can still read completely.)*

## 4. Pixel Conversion
- **Zero-crop check (1 px white border)**:
  - If the 1 px white border is visible on **left AND right** (inside the red and blue 20 px edge bars), horizontal crop is **0 px** (at most 1 px).
  - If the white border is missing on a side, at least **2 px** is cropped on that side.
  - If the red bar (`0..19`) or blue bar (`3820..3839`) is completely gone, at least **20 px** is cropped on that side.
- **Approximate crop from tick labels**:
  - `missing_left_px  ~= X`  (first / leftmost fully visible tick label)
  - `missing_right_px ~= 3840 - Y`  (where `Y` is the last / rightmost fully visible tick label)
  - `total_cropped_px ~= missing_left_px + missing_right_px`
  - `visible_width_px ~= Y - X` (resolution: +/- 50 px from 100 px ticks; note `0` and `3800` labels are inset slightly inside the 20 px red/blue edge bars).

## 5. Regenerating (Deterministic, Stdlib Only)
```bash
python3 patterns/make_cropcal_pattern.py
```
