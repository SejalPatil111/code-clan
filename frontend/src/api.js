// Defaults to "/api", which the Vite dev server proxies to FastAPI (see vite.config.js).
// VITE_* variables are embedded in browser code: never put secrets in them.
const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const LEGACY_TOKEN_KEY = "codeclan_token";
const USER_KEY = "codeclan_user";
const CSRF_COOKIE_NAME = "codeclan_csrf";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function readCookie(name) {
  const prefix = `${name}=`;
  const parts = (document.cookie || "").split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return "";
}

// =========================================================
// SESSION HELPERS (HttpOnly cookie holds the token; never in localStorage)
// =========================================================

export function getStoredSession() {
  // Remove any legacy token left in localStorage from before HttpOnly cookies.
  localStorage.removeItem(LEGACY_TOKEN_KEY);
  const userRaw = sessionStorage.getItem(USER_KEY);
  if (!userRaw) return null;
  try {
    return { user: JSON.parse(userRaw) };
  } catch {
    return null;
  }
}

export function storeSession(_token, user) {
  localStorage.removeItem(LEGACY_TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  if (user) {
    sessionStorage.setItem(USER_KEY, JSON.stringify(user));
  }
}

export function clearSession() {
  localStorage.removeItem(LEGACY_TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  sessionStorage.removeItem(USER_KEY);
}

// Called when the API rejects the session (expired / revoked / deactivated).
let unauthorizedHandler = null;
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

async function request(path, { method = "GET", body, errorMessage = "Request failed", suppressAuthRedirect = false } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE_METHODS.has(method.toUpperCase())) {
    const csrf = readCookie(CSRF_COOKIE_NAME);
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    credentials: "same-origin",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    if (res.status === 401 && !suppressAuthRedirect && unauthorizedHandler) unauthorizedHandler();
    const detail = Array.isArray(errorData.detail)
      ? errorData.detail.map((d) => d.msg).join(", ")
      : errorData.detail;
    throw new Error(detail || errorMessage);
  }
  if (res.status === 204) return null;
  return res.json();
}

function withQuery(path, params) {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") qs.append(k, v);
  });
  const s = qs.toString();
  return s ? `${path}?${s}` : path;
}

// =========================================================
// AUTH
// =========================================================

// Keycloak single sign-on (browser navigations, not fetch calls).
export const ssoLoginUrl = `${API_BASE}/auth/sso/login`;
export const ssoLogoutUrl = `${API_BASE}/auth/sso/logout`;
const SSO_KEY = "codeclan_sso_enabled";

export function fetchSsoConfig() {
  return request("/auth/sso/config", { errorMessage: "Could not load login options", suppressAuthRedirect: true }).then(
    (cfg) => {
      sessionStorage.setItem(SSO_KEY, cfg.sso_enabled ? "1" : "0");
      return cfg;
    },
  );
}

export function isSsoEnabled() {
  return sessionStorage.getItem(SSO_KEY) === "1";
}

export function login(email, password) {
  return request("/auth/login", { method: "POST", body: { email, password }, errorMessage: "Login failed" });
}

export function register({ name, email, password, role, invite_code }) {
  return request("/auth/register", {
    method: "POST",
    body: { name, email, password, role, invite_code },
    errorMessage: "Registration failed",
  });
}

export function fetchMe() {
  return request("/auth/me", { errorMessage: "Session expired", suppressAuthRedirect: true });
}

export function logoutSession() {
  return request("/auth/logout", {
    method: "POST",
    errorMessage: "Failed to sign out",
    suppressAuthRedirect: true,
  });
}

export function changePassword(currentPassword, newPassword) {
  return request("/auth/change-password", {
    method: "POST",
    body: { current_password: currentPassword, new_password: newPassword },
    errorMessage: "Failed to change password",
  });
}

export function logoutAllSessions() {
  return request("/auth/logout-all", {
    method: "POST",
    errorMessage: "Failed to sign out of all sessions",
  });
}

export function resetPassword({ email, reset_code, new_password }) {
  return request("/auth/reset-password", {
    method: "POST",
    body: { email, reset_code, new_password },
    errorMessage: "Password reset failed",
  });
}

// =========================================================
// CORE RESOURCES
// =========================================================

export function fetchUsers(role = null) {
  return request(withQuery("/users", { role }), { errorMessage: "Failed to fetch users" });
}

export function fetchManagedUsers({ role, status, search } = {}) {
  return request(withQuery("/users/management", { role, status, search }), {
    errorMessage: "Failed to load users",
  });
}

export function createUser({ name, email, role = "student", course_id = null, roll_number = null }) {
  return request("/users", {
    method: "POST",
    body: {
      name,
      email,
      role,
      course_id: course_id ? Number(course_id) : null,
      roll_number: roll_number ? String(roll_number).trim() : null,
    },
    errorMessage: "Failed to provision user",
  });
}

export function reissueUserInvite(userId) {
  return request(`/users/${userId}/invite`, {
    method: "POST",
    errorMessage: "Failed to re-issue invite code",
  });
}

export function issueUserResetCode(userId) {
  return request(`/users/${userId}/reset-code`, {
    method: "POST",
    errorMessage: "Failed to issue password reset code",
  });
}

export function fetchProblems(filters = {}) {
  return request(
    withQuery("/problems", {
      difficulty: filters.difficulty,
      topic: filters.topic,
      search: filters.search,
      skip: filters.skip,
      limit: filters.limit ?? 500,
    }),
    { errorMessage: "Failed to fetch problems" }
  );
}

export function fetchProblemById(id) {
  return request(`/problems/${id}`, { errorMessage: "Failed to fetch problem details" });
}

export function createProblem(problemData) {
  return request("/problems", { method: "POST", body: problemData, errorMessage: "Failed to create problem" });
}

export function addProblemTestCase(problemId, testCaseData) {
  return request(`/problems/${problemId}/test-cases`, {
    method: "POST",
    body: testCaseData,
    errorMessage: "Failed to add test case",
  });
}

export function fetchProblemTestCases(problemId) {
  return request(`/problems/${problemId}/test-cases`, {
    errorMessage: "Failed to fetch problem test cases",
  });
}

export function fetchEnvironments() {
  return request("/environments", {
    errorMessage: "Failed to fetch execution environments",
  });
}

export function fetchProblemDatasets(problemId, includeContent = false) {
  return request(withQuery(`/problems/${problemId}/datasets`, { include_content: includeContent }), {
    errorMessage: "Failed to fetch problem datasets",
  });
}

export function addProblemDataset(problemId, datasetData) {
  return request(`/problems/${problemId}/datasets`, {
    method: "POST",
    body: datasetData,
    errorMessage: "Failed to upload dataset",
  });
}

export function deleteProblemDataset(problemId, datasetId) {
  return request(`/problems/${problemId}/datasets/${datasetId}`, {
    method: "DELETE",
    errorMessage: "Failed to delete dataset",
  });
}

export function runSampleCases({ problem_id, language, code, files, entry_point }) {
  return request("/submissions/run-samples", {
    method: "POST",
    body: { problem_id, language, code, files, entry_point },
    errorMessage: "Sample execution failed",
  });
}

export function fetchSubmissions(filters = {}) {
  return request(
    withQuery("/submissions", {
      user_id: filters.user_id,
      problem_id: filters.problem_id,
      submission_type: filters.submission_type,
      student_search: filters.student_search,
      problem_search: filters.problem_search,
      language: filters.language,
      status: filters.status,
      date_from: filters.date_from,
      date_to: filters.date_to,
      sort_by: filters.sort_by,
      limit: filters.limit || 250,
    }),
    { errorMessage: "Failed to fetch submissions" }
  );
}

export function fetchGroupedSubmissionsByStudent(filters = {}) {
  return request(
    withQuery("/submissions/grouped/by-student", {
      student_search: filters.student_search,
      problem_search: filters.problem_search,
      problem_id: filters.problem_id,
      submission_type: filters.submission_type,
      language: filters.language,
      status: filters.status,
      date_from: filters.date_from,
      date_to: filters.date_to,
      sort_by: filters.sort_by,
    }),
    { errorMessage: "Failed to fetch grouped student submissions" }
  );
}

export function fetchGroupedSubmissionsByProblem(filters = {}) {
  return request(
    withQuery("/submissions/grouped/by-problem", {
      user_id: filters.user_id,
      submission_type: filters.submission_type,
      problem_search: filters.problem_search,
    }),
    { errorMessage: "Failed to fetch grouped problem submissions" }
  );
}

export function fetchSubmissionById(submissionId) {
  return request(`/submissions/${submissionId}`, {
    errorMessage: "Failed to fetch submission details",
  });
}

export function createSubmission(submissionData) {
  return request("/submissions", {
    method: "POST",
    body: submissionData,
    errorMessage: "Failed to record submission",
  });
}

export function fetchAssignments(filters = {}) {
  return request(
    withQuery("/assignments", {
      student_id: filters.student_id,
      created_by: filters.created_by,
      search: filters.search,
    }),
    { errorMessage: "Failed to fetch assignments" }
  );
}

export function createAssignment(assignmentData) {
  return request("/assignments", {
    method: "POST",
    body: assignmentData,
    errorMessage: "Failed to create assignment",
  });
}

export function fetchPracticals(filters = {}) {
  return request(
    withQuery("/practicals", {
      student_id: filters.student_id,
      subject_name: filters.subject_name,
      search: filters.search,
    }),
    { errorMessage: "Failed to fetch academic practicals" }
  );
}

export function createPractical(practicalData) {
  return request("/practicals", {
    method: "POST",
    body: practicalData,
    errorMessage: "Failed to create academic practical",
  });
}

export function bulkAssignPracticals(payload) {
  return request("/practicals/assign", {
    method: "POST",
    body: payload,
    errorMessage: "Failed to assign practicals to students",
  });
}

export function startPractical(practicalId) {
  return request(`/practicals/${practicalId}/start`, {
    method: "POST",
    errorMessage: "Failed to start practical",
  });
}

export function submitPractical(practicalId, payload) {
  return request(`/practicals/${practicalId}/submit`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to submit practical",
  });
}

export function evaluateStudentPractical(practicalId, studentId, payload) {
  return request(`/practicals/${practicalId}/students/${studentId}/evaluate`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to evaluate student practical",
  });
}

export function fetchCodingTests(filters = {}) {
  return request(
    withQuery("/coding-tests", {
      student_id: filters.student_id,
      search: filters.search,
    }),
    { errorMessage: "Failed to fetch coding tests" }
  );
}

export function createCodingTest(testData) {
  return request("/coding-tests", { method: "POST", body: testData, errorMessage: "Failed to create coding test" });
}

export function completeCodingTest(testId) {
  return request(`/coding-tests/${testId}/complete`, {
    method: "POST",
    errorMessage: "Failed to record test completion",
  });
}

export function fetchLeaderboard() {
  return request("/leaderboard", { errorMessage: "Failed to fetch leaderboard" });
}

// =========================================================
// ROLE-BASED DASHBOARDS
// =========================================================

export function fetchTeacherOverview() {
  return request("/teacher/overview", { errorMessage: "Failed to load teacher dashboard" });
}

export function fetchStudentRoster({
  courseId = "",
  academicYear = "",
  division = "",
  rollNumber = "",
  search = "",
  includeInactive = true,
} = {}) {
  return request(
    withQuery("/teacher/students", {
      course_id: courseId || undefined,
      academic_year: academicYear || undefined,
      division: division || undefined,
      roll_number: rollNumber || undefined,
      search: search || undefined,
      include_inactive: includeInactive ? "true" : "false",
    }),
    { errorMessage: "Failed to load student roster" }
  );
}

export function fetchStudentOverview() {
  return request("/student/overview", { errorMessage: "Failed to load student dashboard" });
}

export function fetchExecutionSecurityStatus() {
  return request("/execution/security-status", { errorMessage: "Failed to load execution security status" });
}

export function fetchExecutionMetrics() {
  return request("/execution/metrics", { errorMessage: "Failed to load execution metrics" });
}

// =========================================================
// PHASE 2: TEACHER CRUD (EDIT & SOFT-DELETE)
// =========================================================

export function updateProblem(problemId, payload) {
  return request(`/problems/${problemId}`, { method: "PATCH", body: payload, errorMessage: "Failed to update problem" });
}

export function deleteProblem(problemId, permanent = false) {
  return request(`/problems/${problemId}${permanent ? "?permanent=true" : ""}`, { method: "DELETE", errorMessage: "Failed to delete problem" });
}

export function updateAssignment(assignmentId, payload) {
  return request(`/assignments/${assignmentId}`, { method: "PATCH", body: payload, errorMessage: "Failed to update assignment" });
}

export function deleteAssignment(assignmentId, permanent = false) {
  return request(`/assignments/${assignmentId}${permanent ? "?permanent=true" : ""}`, { method: "DELETE", errorMessage: "Failed to delete assignment" });
}

export function updateCodingTest(testId, payload) {
  return request(`/coding-tests/${testId}`, { method: "PATCH", body: payload, errorMessage: "Failed to update coding test" });
}

export function deleteCodingTest(testId, permanent = false) {
  return request(`/coding-tests/${testId}${permanent ? "?permanent=true" : ""}`, { method: "DELETE", errorMessage: "Failed to delete coding test" });
}

export function updatePractical(practicalId, payload) {
  return request(`/practicals/${practicalId}`, { method: "PATCH", body: payload, errorMessage: "Failed to update practical" });
}

export function deletePractical(practicalId, permanent = false) {
  return request(`/practicals/${practicalId}${permanent ? "?permanent=true" : ""}`, { method: "DELETE", errorMessage: "Failed to delete practical" });
}

export function fetchContentImpact(entityType, entityId) {
  return request(`/teacher/content/${entityType}/${entityId}/impact`, {
    errorMessage: "Failed to load activity impact summary",
  });
}

// =========================================================
// PHASE 4: ADMIN USER MANAGEMENT
// =========================================================

export function fetchAdminUsers({ search = "", role = "", status = "", skip = 0, limit = 100 } = {}) {
  return request(withQuery("/admin/users", { search, role, status, skip, limit }), {
    errorMessage: "Failed to load admin user list",
  });
}

export function adminEnrollStudent(userId, { course_id, roll_number }) {
  return request(`/admin/users/${userId}/enroll`, {
    method: "POST",
    body: {
      course_id: Number(course_id),
      roll_number: String(roll_number).trim(),
    },
    errorMessage: "Failed to enroll student with roll number",
  });
}

export function changeUserRole(userId, role) {
  return request(`/admin/users/${userId}/role`, {
    method: "PATCH",
    body: { role },
    errorMessage: "Failed to update user role",
  });
}

export function deactivateUser(userId) {
  return request(`/admin/users/${userId}/deactivate`, {
    method: "POST",
    errorMessage: "Failed to deactivate user",
  });
}

export function reactivateUser(userId) {
  return request(`/admin/users/${userId}/reactivate`, {
    method: "POST",
    errorMessage: "Failed to reactivate user",
  });
}

export function fetchStudentDeletionPreview(userId) {
  return request(`/admin/users/${userId}/deletion-preview`, {
    errorMessage: "Failed to load student deletion preview",
  });
}

export function permanentlyDeleteStudent(userId, confirmEmail) {
  return request(withQuery(`/admin/users/${userId}`, { confirm_email: confirmEmail }), {
    method: "DELETE",
    errorMessage: "Failed to permanently delete student",
  });
}

// =========================================================
// ADMIN DATA MANAGEMENT, GRADUATED BATCH PURGE & AUDIT LOGS
// =========================================================

export function fetchStorageReport() {
  return request("/admin/data/storage-report", {
    errorMessage: "Failed to load database storage report",
  });
}

export function createVerifiedBackup() {
  return request("/admin/data/backup", {
    method: "POST",
    errorMessage: "Failed to create verified database backup",
  });
}

export function fetchGraduatedBatchPreview({ course_id, academic_year, division, batch } = {}) {
  return request(
    withQuery("/admin/data/batch-preview", {
      course_id: course_id || undefined,
      academic_year: academic_year || undefined,
      division: division || undefined,
      batch: batch || undefined,
    }),
    { errorMessage: "Failed to preview graduated batch" }
  );
}

export function executeGraduatedBatchPurge(payload) {
  return request("/admin/data/batch-purge", {
    method: "POST",
    body: payload,
    errorMessage: "Failed to execute graduated batch purge",
  });
}

export function fetchAuditLogs({ action = "", limit = 100, skip = 0 } = {}) {
  return request(withQuery("/admin/audit-logs", { action: action || undefined, limit, skip }), {
    errorMessage: "Failed to load audit logs",
  });
}

// =========================================================
// PHASE 6: AI MENTOR (GEMINI FLASH)
// =========================================================

export function fetchMentorStatus() {
  return request("/ai-mentor/status", { errorMessage: "Failed to load AI Mentor status" });
}

export function fetchMentorConversations() {
  return request("/ai-mentor/conversations", { errorMessage: "Failed to load conversations" });
}

export function createMentorConversation(title = null) {
  return request("/ai-mentor/conversations", {
    method: "POST",
    body: { title },
    errorMessage: "Failed to start conversation",
  });
}

export function fetchMentorConversation(conversationId) {
  return request(`/ai-mentor/conversations/${conversationId}`, {
    errorMessage: "Failed to load conversation",
  });
}

export function sendMentorMessage(conversationId, payload) {
  return request(`/ai-mentor/conversations/${conversationId}/messages`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to get AI Mentor response",
  });
}

export function clearMentorConversation(conversationId) {
  return request(`/ai-mentor/conversations/${conversationId}/clear`, {
    method: "POST",
    errorMessage: "Failed to clear conversation",
  });
}

export function deleteMentorConversation(conversationId) {
  return request(`/ai-mentor/conversations/${conversationId}`, {
    method: "DELETE",
    errorMessage: "Failed to delete conversation",
  });
}

// =========================================================
// PHASE 7: CODING TEST PROCTORING
// =========================================================

export function logProctoringEvent(testId, eventType, detail = null) {
  return request(`/coding-tests/${testId}/proctoring/events`, {
    method: "POST",
    body: {
      event_type: eventType,
      detail,
      client_time: new Date().toISOString(),
    },
    errorMessage: "Failed to log proctoring event",
    suppressAuthRedirect: true,
  });
}

export function fetchTestProctoringSummary(testId) {
  return request(`/coding-tests/${testId}/proctoring/summary`, {
    errorMessage: "Failed to load proctoring summary",
  });
}

export function fetchTeacherProctoringOverview() {
  return request("/teacher/proctoring/overview", {
    errorMessage: "Failed to load proctoring overview",
  });
}


// =========================================================
// DEADLINE PENALTY SYSTEM
// =========================================================

export function fetchActivityPenaltySettings(activityType, activityId) {
  return request(`/activities/${activityType}/${activityId}/penalty-settings`, {
    errorMessage: "Failed to load penalty settings",
  });
}

export function updateActivityPenaltySettings(activityType, activityId, payload) {
  return request(`/activities/${activityType}/${activityId}/penalty-settings`, {
    method: "PUT",
    body: payload,
    errorMessage: "Failed to update penalty settings",
  });
}

export function fetchActivityPenalties(activityType, activityId) {
  return request(`/activities/${activityType}/${activityId}/penalties`, {
    errorMessage: "Failed to load activity penalties",
  });
}

export function fetchStudentPenalties({ studentId = null, includeCleared = false } = {}) {
  return request(
    withQuery("/student/penalties", {
      student_id: studentId,
      include_cleared: includeCleared ? "true" : undefined,
    }),
    { errorMessage: "Failed to load penalties" }
  );
}

export function excuseStudentPenalty(penaltyId, reason = "") {
  return request(`/penalties/${penaltyId}/excuse`, {
    method: "POST",
    body: { reason: reason || null },
    errorMessage: "Failed to excuse penalty",
  });
}

export function unexcuseStudentPenalty(penaltyId) {
  return request(`/penalties/${penaltyId}/unexcuse`, {
    method: "POST",
    errorMessage: "Failed to restore penalty",
  });
}

export function fetchPenaltyEvents(penaltyId) {
  return request(`/penalties/${penaltyId}/events`, {
    errorMessage: "Failed to load penalty history",
  });
}

export function syncAllPenalties() {
  return request("/penalties/sync", {
    method: "POST",
    errorMessage: "Failed to synchronize penalties",
  });
}

// =========================================================
// PERFORMANCE ANALYTICS (STUDENT & TEACHER)
// =========================================================

export function fetchStudentAnalytics({ period = "monthly", startDate = "", endDate = "" } = {}) {
  return request(
    withQuery("/student/analytics/summary", {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
    }),
    { errorMessage: "Failed to load student performance analytics" }
  );
}

export function fetchTeacherClassAnalytics({
  period = "monthly",
  startDate = "",
  endDate = "",
  courseId = "",
  academicYear = "",
  division = "",
  rollNumber = "",
  activityType = "",
  studentId = "",
  assignmentId = "",
  practicalId = "",
  codingTestId = "",
} = {}) {
  return request(
    withQuery("/teacher/analytics/class", {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      course_id: courseId || undefined,
      academic_year: academicYear || undefined,
      division: division || undefined,
      roll_number: rollNumber || undefined,
      activity_type: activityType || undefined,
      student_id: studentId || undefined,
      assignment_id: assignmentId || undefined,
      practical_id: practicalId || undefined,
      coding_test_id: codingTestId || undefined,
    }),
    { errorMessage: "Failed to load class performance analytics" }
  );
}

export function fetchTeacherStudentAnalytics(
  studentId,
  { period = "monthly", startDate = "", endDate = "", activityType = "", courseId = "" } = {}
) {
  return request(
    withQuery(`/teacher/analytics/student/${studentId}`, {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      activity_type: activityType || undefined,
      course_id: courseId || undefined,
    }),
    { errorMessage: "Failed to load individual student analytics" }
  );
}

// =========================================================
// REPORT EXPORT (EXCEL, CSV, PDF, WORD)
// =========================================================

export async function downloadTeacherReport({
  category,
  format = "xlsx",
  courseId = "",
  studentId = "",
  period = "monthly",
  startDate = "",
  endDate = "",
  assignmentId = "",
  practicalId = "",
  codingTestId = "",
  activityType = "",
  submissionStatus = "",
  includeCharts = true,
}) {
  const path = withQuery("/teacher/reports/export", {
    category,
    format,
    course_id: courseId || undefined,
    student_id: studentId || undefined,
    period,
    start_date: startDate || undefined,
    end_date: endDate || undefined,
    assignment_id: assignmentId || undefined,
    practical_id: practicalId || undefined,
    coding_test_id: codingTestId || undefined,
    activity_type: activityType || undefined,
    submission_status: submissionStatus || undefined,
    include_charts: includeCharts ? "true" : "false",
  });

  const res = await fetch(`${API_BASE}${path}`, {
    method: "GET",
    credentials: "same-origin",
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    if (res.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new Error(errorData.detail || "Failed to export report");
  }

  const blob = await res.blob();
  const disp = res.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : `codeclan_${category}.${format}`;

  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
  return filename;
}


// =========================================================
// COURSE & CLASS MANAGEMENT SYSTEM
// =========================================================

export function fetchCourses({ status = "active", search = "", department = "", academicYear = "" } = {}) {
  return request(
    withQuery("/courses", {
      status,
      search: search || undefined,
      department: department || undefined,
      academic_year: academicYear || undefined,
    }),
    { errorMessage: "Failed to load courses" }
  );
}

export function createCourse(payload) {
  return request("/courses", { method: "POST", body: payload, errorMessage: "Failed to create course" });
}

export function fetchCourseDetail(courseId) {
  return request(`/courses/${courseId}`, { errorMessage: "Failed to load course details" });
}

export function updateCourse(courseId, payload) {
  return request(`/courses/${courseId}`, { method: "PATCH", body: payload, errorMessage: "Failed to update course" });
}

export function archiveCourse(courseId) {
  return request(`/courses/${courseId}`, { method: "DELETE", errorMessage: "Failed to archive course" });
}

export function regenerateCourseJoinCode(courseId) {
  return request(`/courses/${courseId}/regenerate-join-code`, {
    method: "POST",
    errorMessage: "Failed to regenerate join code",
  });
}

export function joinCourseByCode(joinCode) {
  return request("/courses/join", {
    method: "POST",
    body: { join_code: joinCode },
    errorMessage: "Failed to join course",
  });
}

export function fetchCourseTeachers(courseId) {
  return request(`/courses/${courseId}/teachers`, { errorMessage: "Failed to load course teachers" });
}

export function addCourseTeacher(courseId, payload) {
  return request(`/courses/${courseId}/teachers`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to add teacher to course",
  });
}

export function updateCourseTeacherRole(courseId, userId, teacherRole) {
  return request(`/courses/${courseId}/teachers/${userId}`, {
    method: "PATCH",
    body: { teacher_role: teacherRole },
    errorMessage: "Failed to update teacher role",
  });
}

export function removeCourseTeacher(courseId, userId) {
  return request(`/courses/${courseId}/teachers/${userId}`, {
    method: "DELETE",
    errorMessage: "Failed to remove teacher",
  });
}

export function transferCourseOwnership(courseId, newOwnerId) {
  return request(`/courses/${courseId}/transfer-ownership`, {
    method: "POST",
    body: { new_owner_id: newOwnerId },
    errorMessage: "Failed to transfer course ownership",
  });
}

export function fetchCourseStudents(courseId, { search = "", rollNumber = "", sortBy = "roll_number", includeInactive = false } = {}) {
  return request(
    withQuery(`/courses/${courseId}/students`, {
      search: search || undefined,
      roll_number: rollNumber || undefined,
      sort_by: sortBy || undefined,
      include_inactive: includeInactive ? "true" : undefined,
    }),
    { errorMessage: "Failed to load enrolled students" }
  );
}

export function updateStudentRollNumber(courseId, studentId, rollNumber) {
  return request(`/courses/${courseId}/students/${studentId}/roll-number`, {
    method: "PUT",
    body: { roll_number: rollNumber === "" ? null : String(rollNumber) },
    errorMessage: "Failed to update roll number",
  });
}

export function bulkUpdateRollNumbers(courseId, entries) {
  return request(`/courses/${courseId}/students/roll-numbers/bulk`, {
    method: "POST",
    body: { entries },
    errorMessage: "Failed to bulk assign roll numbers",
  });
}

export function previewRollNumberSelection(courseId, payload) {
  return request(`/courses/${courseId}/students/resolve-selection`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to preview student selection",
  });
}

export function assignCodingTestStudents(testId, payload) {
  return request(`/coding-tests/${testId}/assign`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to assign coding test",
  });
}

export function previewCourseCreationStudents(payload) {
  return request("/courses/preview-students", {
    method: "POST",
    body: payload,
    errorMessage: "Failed to preview students for course/clan",
  });
}

export function fetchAvailableCourseStudents(courseId, search = "") {
  return request(
    withQuery(`/courses/${courseId}/available-students`, { search: search || undefined }),
    { errorMessage: "Failed to search students" }
  );
}

export function enrollCourseStudents(courseId, studentIds) {
  return request(`/courses/${courseId}/students`, {
    method: "POST",
    body: { student_ids: studentIds },
    errorMessage: "Failed to enroll students",
  });
}

export function importCourseStudentsFile(courseId, filename, contentB64) {
  return request(`/courses/${courseId}/students/import`, {
    method: "POST",
    body: { filename, content_b64: contentB64 },
    errorMessage: "Failed to import students",
  });
}

export function removeCourseStudent(courseId, studentId) {
  return request(`/courses/${courseId}/students/${studentId}`, {
    method: "DELETE",
    errorMessage: "Failed to remove student",
  });
}

export function transferCourseStudent(courseId, studentId, targetCourseId) {
  return request(`/courses/${courseId}/students/${studentId}/transfer`, {
    method: "POST",
    body: { target_course_id: targetCourseId },
    errorMessage: "Failed to transfer student",
  });
}

export function fetchCourseActivities(courseId) {
  return request(`/courses/${courseId}/activities`, { errorMessage: "Failed to load course activities" });
}

export function attachCourseActivity(courseId, activityType, activityId) {
  return request(`/courses/${courseId}/activities`, {
    method: "POST",
    body: { activity_type: activityType, activity_id: activityId },
    errorMessage: "Failed to assign activity to course",
  });
}

export function detachCourseActivity(courseId, activityType, activityId) {
  return request(`/courses/${courseId}/activities/${activityType}/${activityId}`, {
    method: "DELETE",
    errorMessage: "Failed to remove activity from course",
  });
}

export function fetchCourseLeaderboard(courseId, period = "overall") {
  return request(withQuery(`/courses/${courseId}/leaderboard`, { period }), {
    errorMessage: "Failed to load course leaderboard",
  });
}

export function fetchCourseAnalytics(courseId, { period = "monthly", startDate = "", endDate = "" } = {}) {
  return request(
    withQuery(`/courses/${courseId}/analytics`, {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
    }),
    { errorMessage: "Failed to load course analytics" }
  );
}

export function fetchCourseStudentAnalytics(courseId, studentId, { period = "monthly", startDate = "", endDate = "" } = {}) {
  return request(
    withQuery(`/courses/${courseId}/analytics/student/${studentId}`, {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
    }),
    { errorMessage: "Failed to load student course analytics" }
  );
}

export function fetchMyCourseAnalytics(courseId, { period = "monthly", startDate = "", endDate = "" } = {}) {
  return request(
    withQuery(`/courses/${courseId}/my-analytics`, {
      period,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
    }),
    { errorMessage: "Failed to load your course analytics" }
  );
}

export async function downloadCourseReport(
  courseId,
  {
    category,
    format = "xlsx",
    studentId = "",
    period = "monthly",
    startDate = "",
    endDate = "",
    activityType = "",
    submissionStatus = "",
    includeCharts = true,
  }
) {
  const path = withQuery(`/courses/${courseId}/reports/export`, {
    category,
    format,
    student_id: studentId || undefined,
    period,
    start_date: startDate || undefined,
    end_date: endDate || undefined,
    activity_type: activityType || undefined,
    submission_status: submissionStatus || undefined,
    include_charts: includeCharts ? "true" : "false",
  });

  const res = await fetch(`${API_BASE}${path}`, {
    method: "GET",
    credentials: "same-origin",
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    if (res.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new Error(errorData.detail || "Failed to export course report");
  }

  const blob = await res.blob();
  const disp = res.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : `codeclan_course_${courseId}_${category}.${format}`;

  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
  return filename;
}

// =========================================================
// PHASE 2: ASYNC REDIS-BACKED REPORT GENERATION JOBS
// =========================================================

export function createReportJob({
  category,
  format = "xlsx",
  courseId = null,
  studentId = "",
  period = "monthly",
  startDate = "",
  endDate = "",
  academicYear = "",
  division = "",
  rollNumber = "",
  activityType = "",
  submissionStatus = "",
  includeCharts = true,
}) {
  return request("/teacher/reports/jobs", {
    method: "POST",
    body: {
      category,
      format,
      course_id: courseId ? Number(courseId) : null,
      student_id: studentId ? Number(studentId) : null,
      period,
      start_date: startDate || null,
      end_date: endDate || null,
      academic_year: academicYear || null,
      division: division || null,
      roll_number: rollNumber || null,
      activity_type: activityType || null,
      submission_status: submissionStatus || null,
      include_charts: Boolean(includeCharts),
    },
    errorMessage: "Failed to queue report generation job",
  });
}

export function fetchReportJobs() {
  return request("/teacher/reports/jobs", {
    errorMessage: "Failed to load report jobs",
  });
}

export function fetchReportJobStatus(jobId) {
  return request(`/teacher/reports/jobs/${encodeURIComponent(jobId)}`, {
    errorMessage: "Failed to check report job status",
  });
}

export function cancelReportJob(jobId) {
  return request(`/teacher/reports/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
    errorMessage: "Failed to cancel report job",
  });
}

export async function downloadReportJobFile(jobId, fallbackFilename = "codeclan_report") {
  const res = await fetch(`${API_BASE}/teacher/reports/jobs/${encodeURIComponent(jobId)}/download`, {
    method: "GET",
    credentials: "same-origin",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    if (res.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new Error(errorData.detail || "Failed to download generated report");
  }
  const blob = await res.blob();
  const disp = res.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : fallbackFilename;
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
  return filename;
}


// =========================================================
// CLAN-SPECIFIC LEADERBOARDS & 15-DAY XP SEASONS
// =========================================================

export function fetchLeaderboardClans() {
  return request("/leaderboard/clans", {
    errorMessage: "Failed to load clan leaderboards list",
  });
}

export function fetchClanLeaderboard(courseId) {
  return request(`/leaderboard/clans/${courseId}`, {
    errorMessage: "Failed to load clan leaderboard",
  });
}

export function fetchClanSeasonResults(courseId, seasonId) {
  return request(`/leaderboard/clans/${courseId}/seasons/${seasonId}`, {
    errorMessage: "Failed to load historical season results",
  });
}

export function runSeasonTransitions() {
  return request("/admin/leaderboard/run-transitions", {
    method: "POST",
    errorMessage: "Failed to run season transition check",
  });
}

// =========================================================
// ADMIN CLAN MANAGEMENT & PERMANENT CLAN DELETION
// =========================================================

export function fetchAdminClans({ search = "", academic_year = "", division = "", status = "" } = {}) {
  return request(
    withQuery("/admin/clans", {
      search: search || undefined,
      academic_year: academic_year || undefined,
      division: division || undefined,
      status: status || undefined,
    }),
    { errorMessage: "Failed to load clans" }
  );
}

export function fetchClanDeletionPreview(courseId) {
  return request(`/admin/clans/${courseId}/deletion-preview`, {
    errorMessage: "Failed to load clan deletion impact preview",
  });
}

export function archiveAdminClan(courseId) {
  return request(`/admin/clans/${courseId}/archive`, {
    method: "POST",
    errorMessage: "Failed to archive clan",
  });
}

export async function exportClanAcademicReport(courseId, format = "xlsx") {
  const headers = {};
  const csrf = readCookie(CSRF_COOKIE_NAME);
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const res = await fetch(`${API_BASE}/admin/clans/${courseId}/export-report?format=${encodeURIComponent(format)}`, {
    method: "POST",
    headers,
    credentials: "same-origin",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    if (res.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new Error(errorData.detail || "Failed to export clan academic report");
  }
  const exportRef = res.headers.get("X-Report-Export-Ref") || `CLAN-${courseId}-EXPORT-${Date.now()}.${format}`;
  const blob = await res.blob();
  const disp = res.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : `clan_${courseId}_report.${format}`;
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
  return { exportRef, filename };
}

export function executePermanentClanDeletion(courseId, payload) {
  return request(`/admin/clans/${courseId}/delete`, {
    method: "POST",
    body: payload,
    errorMessage: "Failed to permanently delete clan",
  });
}


// =========================================================
// PERSISTENT BACKUP MANAGEMENT & 3-LEVEL VERIFICATION
// =========================================================

export function fetchBackups() {
  return request("/admin/data/backups", {
    errorMessage: "Failed to load database backups",
  });
}

export function verifyBackupById(backupId) {
  return request(`/admin/data/backups/${encodeURIComponent(backupId)}/verify`, {
    method: "POST",
    errorMessage: "Failed to verify backup integrity",
  });
}

export function testRestoreBackup(backupId) {
  return request(`/admin/data/backups/${encodeURIComponent(backupId)}/test-restore`, {
    method: "POST",
    errorMessage: "Isolated restoration test failed",
  });
}

export function runBackupRetention(dryRun = true) {
  return request(withQuery("/admin/data/backups/retention", { dry_run: dryRun ? "true" : "false" }), {
    method: "POST",
    errorMessage: "Failed to run backup retention check",
  });
}
