// Build-time UI feature flags. Unfinished sections stay hidden unless explicitly enabled.
// Set VITE_ENABLE_PREVIEW_TABS=true to show the Competitions and AI Mentor placeholders.
export const PREVIEW_TABS_ENABLED = import.meta.env.VITE_ENABLE_PREVIEW_TABS === "true";
export const PREVIEW_TABS = ["competitions", "ai_mentor"];
