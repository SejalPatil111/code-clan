export const MAX_ADDITIONAL_TEST_CASES = 30;

/**
 * Shared client-side validation for optional hidden and additional input/output pairs.
 * Returns an error message string if invalid, or null if valid.
 */
export function validateOptionalTestCases({
  hiddenInput = "",
  hiddenOutput = "",
  additionalTestCases = [],
}) {
  const hasHiddenIn = Boolean((hiddenInput || "").trim());
  const hasHiddenOut = Boolean((hiddenOutput || "").trim());
  if (hasHiddenIn !== hasHiddenOut) {
    return "Hidden Grading Test Input and Hidden Grading Expected Output must be provided together (or leave both blank).";
  }

  const list = Array.isArray(additionalTestCases) ? additionalTestCases : [];
  if (list.length > MAX_ADDITIONAL_TEST_CASES) {
    return `You can add at most ${MAX_ADDITIONAL_TEST_CASES} additional test cases.`;
  }

  for (let i = 0; i < list.length; i += 1) {
    const tc = list[i] || {};
    const hasIn = Boolean((tc.input || "").trim());
    const hasOut = Boolean((tc.expected_output || "").trim());
    if (!hasIn || !hasOut) {
      return `Additional Test Case ${i + 1}: both Additional Test Input and Additional Test Expected Output are required (or remove this test case).`;
    }
  }

  return null;
}
