/** Colours the map needs as numbers. Status colours mirror the tokens in styles.css (tests/theme.test.ts checks). */
export type RGB = [number, number, number]

export const MAP: Record<'ground' | 'paper' | 'onMarker' | 'pending' | 'done' | 'danger' | 'stale' | 'camera' | 'cameraPlaced' | 'selected', RGB> = {
  ground: [230, 234, 238],
  paper: [255, 255, 255],
  onMarker: [255, 255, 255],
  pending: [138, 83, 0],
  done: [23, 107, 56],
  danger: [179, 35, 26],
  stale: [125, 134, 144],
  camera: [11, 87, 164],
  cameraPlaced: [104, 68, 150],
  selected: [20, 32, 43],
}

export const FONT_DISPLAY = "Bahnschrift, 'Segoe UI', system-ui, sans-serif"
