export function formatDate(value, withTime = false) {
  if (!value) return "—";
  const d = new Date(value);
  return withTime ? d.toLocaleString() : d.toLocaleDateString();
}

const HONORIFICS = new Set([
  "prof",
  "prof.",
  "dr",
  "dr.",
  "mr",
  "mr.",
  "mrs",
  "mrs.",
  "ms",
  "ms.",
  "mx",
  "mx.",
  "sir",
  "madam",
]);

/**
 * Extracts a clean, human-friendly display name for dashboard greetings.
 * - Preserves honorific + given name (e.g. "Prof. Sejal Sharma" -> "Prof. Sejal")
 * - Uses given name for standard full names (e.g. "Sejal Deshmukh" -> "Sejal")
 * - Gracefully falls back to role label when name is missing or blank.
 */
export function getWelcomeDisplayName(user, fallback = "User") {
  const raw = typeof user?.name === "string" ? user.name.trim().replace(/\s+/g, " ") : "";
  if (!raw) return fallback;
  const parts = raw.split(" ").filter(Boolean);
  if (parts.length === 0) return fallback;
  if (HONORIFICS.has(parts[0].toLowerCase()) && parts.length > 1) {
    return `${parts[0]} ${parts[1]}`;
  }
  return parts[0];
}

export function getUserInitial(user, fallback = "U") {
  const raw = typeof user?.name === "string" ? user.name.trim() : "";
  if (!raw) return fallback;
  return raw.charAt(0).toUpperCase();
}
