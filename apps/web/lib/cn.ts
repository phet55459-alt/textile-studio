/** Merge conditional class names cleanly without external runtime dependencies. */
export function cn(...inputs: Array<string | false | null | undefined>): string {
  return inputs.filter((item): item is string => Boolean(item && item.trim())).join(" ");
}
