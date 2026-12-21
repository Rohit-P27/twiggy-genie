/**
 * Join conditional CSS class names while ignoring empty or falsy values.
 */
export function cn(
  ...classes: ReadonlyArray<string | false | null | undefined>
): string {
  return classes.filter(Boolean).join(" ");
}
