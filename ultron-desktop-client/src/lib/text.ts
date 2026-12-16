/**
 * Cleans up legacy UTF-8/Latin-1 mojibake sequences (e.g. âš¡ -> ⚡, smart quotes/dashes)
 * for clean UI rendering.
 */
export function cleanDisplayText(text: string): string {
  return (text || "")
    .replace(/âš¡/g, "⚡")
    .replace(/Âš\s*/g, "")
    .replace(/Â·/g, "·")
    .replace(/Â(?=[^\w\s])/g, "")
    .replace(/â€˜/g, "'")
    .replace(/â€™/g, "'")
    .replace(/â€œ/g, '"')
    .replace(/â€/g, '"')
    .replace(/â€“/g, "-")
    .replace(/â€”/g, "—");
}
