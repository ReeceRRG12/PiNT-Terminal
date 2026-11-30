# PiNT Terminal app icon

Generated for version 0.3.0 with the built-in imagegen tool on 30 November 2026. The original PNG is retained here; ICO and ICNS files contain resized copies for platform packaging. No image-generation API credential or additional runtime dependency is required.

- `pint-terminal.png`: original master with transparent outer corners, used by Qt.
- `pint-terminal.ico`: Windows icon with 16, 24, 32, 48, 64, 128 and 256 pixel PNG frames.
- `pint-terminal.icns`: macOS icon with standard and Retina representations from 16 to 1024 pixels.

The derivatives were made using Qt's smooth image scaling, a standard ICO container and macOS `iconutil`. Both PyInstaller specifications include the runtime assets; setuptools includes the three icon formats in installed packages.

## Generation prompt

Use case: logo-brand. Asset type: production desktop application icon for PiNT Terminal, a professional SSH/network terminal for macOS and Windows. Create one polished original icon, square 1024 by 1024 canvas. A large dark navy rounded-square app tile with a subtle bevel and restrained premium depth, centred on a genuinely transparent background with a small even margin. Within the tile, an extremely clear bold teal terminal prompt glyph > and a short white underscore, arranged as one balanced >_ mark. Integrate a discreet geometric P silhouette into the negative space only if it preserves instant readability of >_. Strong simple silhouette readable at 16 and 32 pixels. Existing app colours: navy #101722, lighter navy #192635, teal #62D6C7, near-white #EDF3FA. Nearly flat front view, crisp edges, minimal gradients, high contrast, restrained teal edge highlight. The artwork should fill about 85 percent of the square canvas. No app name, no extra lettering, no laptop or monitor illustration, no tiny details, no wires, no beer glass, no background scene, no watermark, no icon sheet or mockup. Output only the finished single icon with transparent outer corners and alpha, ready for app packaging.
