import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Clock,
  Download,
  FileSpreadsheet,
  FileText,
  Loader2,
  RefreshCw,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import {
  cancelReportJob,
  createReportJob,
  downloadReportJobFile,
  fetchReportJobs,
  fetchReportJobStatus,
} from "../api";

const FORMATS = [
  { id: "xlsx", label: "Excel (.xlsx)", desc: "Multi-sheet workbook + native charts" },
  { id: "csv_zip", label: "CSV Bundle (.zip)", desc: "Separate CSV per report section" },
  { id: "csv", label: "Single CSV (.csv)", desc: "Consolidated UTF-8 CSV" },
  { id: "pdf", label: "PDF (.pdf)", desc: "Printable report + charts + page numbers" },
  { id: "docx", label: "Word (.docx)", desc: "Editable academic report + charts" },
];

const STATUS_BADGE = {
  queued: { bg: "#eff6ff", color: "#1d4ed8", label: "Queued" },
  processing: { bg: "#fef3c7", color: "#b45309", label: "Processing" },
  completed: { bg: "#ecfdf5", color: "#065f46", label: "Completed" },
  failed: { bg: "#fef2f2", color: "#b91c1c", label: "Failed" },
  expired: { bg: "#f1f5f9", color: "#475569", label: "Expired" },
  cancelled: { bg: "#f1f5f9", color: "#64748b", label: "Cancelled" },
};

export default function ExportReportsModal({
  students = [],
  courseId = null,
  courseName = "",
  defaultStudentId = "",
  defaultScope = "class",
  onClose,
}) {
  const [scope, setScope] = useState(defaultStudentId ? "student" : defaultScope);
  const [reportType, setReportType] = useState("report"); // 'records' | 'report'
  const [studentId, setStudentId] = useState(defaultStudentId ? String(defaultStudentId) : "");
  const [period, setPeriod] = useState("monthly");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [activityType, setActivityType] = useState("");
  const [submissionStatus, setSubmissionStatus] = useState("");
  const [includeCharts, setIncludeCharts] = useState(true);
  const [format, setFormat] = useState("xlsx");

  const [submitting, setSubmitting] = useState(false);
  const [activeJob, setActiveJob] = useState(null);
  const [jobSignature, setJobSignature] = useState("");
  const [recentJobs, setRecentJobs] = useState([]);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(null);
  const pollTimerRef = useRef(null);

  const category =
    scope === "student"
      ? reportType === "records"
        ? "student_records"
        : "student_report"
      : reportType === "records"
      ? "class_records"
      : "class_report";

  const currentSignature = JSON.stringify({
    category,
    format,
    courseId,
    studentId: scope === "student" ? studentId : "",
    period,
    startDate,
    endDate,
    activityType,
    submissionStatus,
    includeCharts,
  });

  const loadRecentJobs = useCallback(async () => {
    try {
      const res = await fetchReportJobs();
      setRecentJobs(res.jobs || []);
    } catch {
      // Non-blocking
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchReportJobs()
      .then((res) => {
        if (!cancelled) setRecentJobs(res.jobs || []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, []);

  // Poll active job while queued or processing
  useEffect(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    if (!activeJob || !["queued", "processing"].includes(activeJob.status)) {
      return;
    }

    const jobId = activeJob.job_id;
    pollTimerRef.current = setInterval(async () => {
      try {
        const updated = await fetchReportJobStatus(jobId);
        setActiveJob(updated);
        if (!["queued", "processing"].includes(updated.status)) {
          clearInterval(pollTimerRef.current);
          pollTimerRef.current = null;
          loadRecentJobs();
          if (updated.status === "completed") {
            setSuccess(`Report ready: ${updated.filename || "download ready"}`);
          } else if (updated.status === "failed") {
            setError(updated.error || "Report generation failed.");
          }
        }
      } catch (err) {
        clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
        setError(err.message || "Lost connection while polling report status.");
      }
    }, 1000);

    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [activeJob, loadRecentJobs]);

  const enqueueJob = async (e) => {
    if (e) e.preventDefault();
    if (scope === "student" && !studentId) {
      setError("Please select a student for individual export.");
      return;
    }
    setSubmitting(true);
    setError(null);
    setSuccess(null);
    try {
      const job = await createReportJob({
        category,
        format,
        courseId,
        studentId: scope === "student" ? studentId : "",
        period,
        startDate,
        endDate,
        activityType,
        submissionStatus,
        includeCharts,
      });
      setJobSignature(currentSignature);
      setActiveJob(job);
      loadRecentJobs();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleDownloadJob = async (job) => {
    setError(null);
    try {
      const filename = await downloadReportJobFile(job.job_id, job.filename || "codeclan_report");
      setSuccess(`Downloaded ${filename}`);
    } catch (err) {
      setError(err.message);
      loadRecentJobs();
    }
  };

  const handleCancelJob = async (jobId) => {
    setError(null);
    try {
      const updated = await cancelReportJob(jobId);
      if (activeJob && activeJob.job_id === jobId) {
        setActiveJob(updated);
      }
      loadRecentJobs();
    } catch (err) {
      setError(err.message);
    }
  };

  const renderStatusBadge = (st) => {
    const cfg = STATUS_BADGE[st] || STATUS_BADGE.queued;
    return (
      <span
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          padding: "2px 8px",
          borderRadius: 999,
          fontSize: 11,
          fontWeight: 700,
          background: cfg.bg,
          color: cfg.color,
        }}
      >
        {st === "processing" && <Loader2 size={11} className="spin" />}
        {st === "queued" && <Clock size={11} />}
        {st === "completed" && <CheckCircle2 size={11} />}
        {st === "failed" && <XCircle size={11} />}
        {cfg.label}
      </span>
    );
  };

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15,23,42,0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 1100,
        padding: 16,
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{ width: "100%", maxWidth: 600, maxHeight: "92vh", overflowY: "auto" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="section-head" style={{ marginBottom: 14 }}>
          <h3 style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 18 }}>
            <FileSpreadsheet size={18} color="#2563eb" />
            {courseName ? `Export Reports — ${courseName}` : "Export Academic Reports"}
          </h3>
          <button className="btn btn-outline btn-sm" onClick={onClose}>
            <X size={14} /> Close
          </button>
        </div>

        {error && <div className="auth-error" style={{ marginBottom: 12 }}>{error}</div>}
        {success && (
          <div
            style={{
              marginBottom: 12,
              padding: "10px 12px",
              borderRadius: 8,
              background: "#ecfdf5",
              color: "#065f46",
              fontSize: 13,
              fontWeight: 600,
            }}
          >
            {success}
          </div>
        )}

        {/* Active background job status panel */}
        {activeJob && (
          <div
            style={{
              marginBottom: 14,
              padding: 12,
              borderRadius: 10,
              border: "1px solid var(--border)",
              background: "var(--surface-alt, #f8fafc)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, fontWeight: 700 }}>
                {renderStatusBadge(activeJob.status)}
                <span>
                  {activeJob.filename || `${activeJob.category} (${(activeJob.format || "").toUpperCase()})`}
                </span>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                {["queued", "processing"].includes(activeJob.status) && (
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={() => handleCancelJob(activeJob.job_id)}
                  >
                    <X size={12} /> Cancel
                  </button>
                )}
                {activeJob.status === "completed" && (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => handleDownloadJob(activeJob)}
                  >
                    <Download size={12} /> Download Now
                  </button>
                )}
                {["failed", "expired", "cancelled"].includes(activeJob.status) && (
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => enqueueJob()}>
                    <RefreshCw size={12} /> Retry
                  </button>
                )}
              </div>
            </div>

            {["queued", "processing"].includes(activeJob.status) && (
              <div style={{ marginTop: 8 }}>
                <div
                  style={{
                    height: 6,
                    borderRadius: 999,
                    background: "#e2e8f0",
                    overflow: "hidden",
                  }}
                >
                  <div
                    style={{
                      width: `${Math.max(10, activeJob.progress || 10)}%`,
                      height: "100%",
                      background: "#2563eb",
                      transition: "width 0.3s ease",
                    }}
                  />
                </div>
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
                  Generating in background ({activeJob.progress || 0}%). You can safely close this dialog and return later.
                </div>
              </div>
            )}
          </div>
        )}

        <form onSubmit={enqueueJob} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Scope</label>
              <select className="form-select" value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="class">Entire Class</option>
                <option value="student">Individual Student</option>
              </select>
            </div>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Report Category</label>
              <select className="form-select" value={reportType} onChange={(e) => setReportType(e.target.value)}>
                <option value="report">Performance Report (with charts)</option>
                <option value="records">Academic Records (marks &amp; penalties)</option>
              </select>
            </div>
          </div>

          {scope === "student" && (
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Select Student</label>
              <select className="form-select" value={studentId} onChange={(e) => setStudentId(e.target.value)}>
                <option value="">— Choose a student —</option>
                {students.map((s) => (
                  <option key={s.id || s.user_id} value={s.id || s.user_id}>
                    {s.name} {s.email ? `(${s.email})` : ""}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Period</label>
              <select className="form-select" value={period} onChange={(e) => setPeriod(e.target.value)}>
                <option value="weekly">Weekly (8 wks)</option>
                <option value="monthly">Monthly (6 mos)</option>
                <option value="custom">Custom Range</option>
              </select>
            </div>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Start Date</label>
              <input
                type="date"
                className="form-input"
                value={startDate}
                onChange={(e) => {
                  setStartDate(e.target.value);
                  setPeriod("custom");
                }}
              />
            </div>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">End Date</label>
              <input
                type="date"
                className="form-input"
                value={endDate}
                onChange={(e) => {
                  setEndDate(e.target.value);
                  setPeriod("custom");
                }}
              />
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Activity Type Filter</label>
              <select className="form-select" value={activityType} onChange={(e) => setActivityType(e.target.value)}>
                <option value="">All Activities</option>
                <option value="coding_test">Coding Tests Only</option>
                <option value="assignment">Assignments Only</option>
                <option value="practical">Practicals Only</option>
              </select>
            </div>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label className="form-label">Submission Status</label>
              <select className="form-select" value={submissionStatus} onChange={(e) => setSubmissionStatus(e.target.value)}>
                <option value="">All Statuses</option>
                <option value="evaluated">Evaluated</option>
                <option value="submitted">Submitted</option>
                <option value="pending">Pending</option>
                <option value="late">Late</option>
                <option value="not attempted">Not Attempted</option>
              </select>
            </div>
          </div>

          <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, cursor: "pointer" }}>
            <input type="checkbox" checked={includeCharts} onChange={(e) => setIncludeCharts(e.target.checked)} />
            Include charts &amp; visualizations in Excel / PDF / Word reports
          </label>

          <div>
            <label className="form-label">Export Format</label>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              {FORMATS.map((f) => (
                <button
                  type="button"
                  key={f.id}
                  onClick={() => setFormat(f.id)}
                  style={{
                    textAlign: "left",
                    padding: "10px 12px",
                    borderRadius: 8,
                    border: format === f.id ? "2px solid var(--primary, #2563eb)" : "1px solid var(--border)",
                    background: format === f.id ? "rgba(37, 99, 235, 0.06)" : "transparent",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 700, fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
                    <FileText size={14} /> {f.label}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>{f.desc}</div>
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn btn-outline" onClick={onClose}>
              Close
            </button>
            {(() => {
              const matchesCurrent = Boolean(activeJob && jobSignature === currentSignature);
              const isGenerating =
                submitting ||
                (matchesCurrent && ["queued", "processing"].includes(activeJob?.status));
              const isReadyToDownload =
                matchesCurrent && activeJob?.status === "completed";

              if (isReadyToDownload) {
                return (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => handleDownloadJob(activeJob)}
                  >
                    <Download size={14} /> Download Report
                  </button>
                );
              }
              return (
                <button type="submit" className="btn btn-primary" disabled={isGenerating}>
                  {isGenerating ? (
                    <>
                      <Loader2 size={14} className="spin" /> Generating Report…
                    </>
                  ) : (
                    <>
                      <FileSpreadsheet size={14} /> Generate Report
                    </>
                  )}
                </button>
              );
            })()}
          </div>
        </form>

        {/* Recent Async Report Jobs */}
        {recentJobs.length > 0 && (
          <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid var(--border)" }}>
            <div style={{ fontSize: 12.5, fontWeight: 700, marginBottom: 8, color: "var(--text-muted)" }}>
              Recent Background Exports (auto-expire after 30 min)
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {recentJobs.slice(0, 5).map((j) => (
                <div
                  key={j.job_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    padding: "6px 10px",
                    borderRadius: 8,
                    border: "1px solid var(--border)",
                    fontSize: 12,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                    {renderStatusBadge(j.status)}
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {j.filename || `${j.category} (${(j.format || "").toUpperCase()})`}
                    </span>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }}>
                    {j.download_ready && (
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={() => handleDownloadJob(j)}
                        title="Download generated report"
                      >
                        <Download size={12} />
                      </button>
                    )}
                    {["queued", "processing", "completed"].includes(j.status) && (
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={() => handleCancelJob(j.job_id)}
                        title={j.status === "completed" ? "Delete file" : "Cancel job"}
                      >
                        <Trash2 size={12} />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
