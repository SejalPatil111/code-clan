import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Database,
  Download,
  Eye,
  FileSpreadsheet,
  HardDrive,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Users,
} from "lucide-react";
import {
  createVerifiedBackup,
  executeGraduatedBatchPurge,
  fetchAuditLogs,
  fetchBackups,
  fetchCourses,
  fetchGraduatedBatchPreview,
  fetchStorageReport,
  testRestoreBackup,
  verifyBackupById,
} from "../api";
import ExportReportsModal from "./ExportReportsModal";
import {
  DataTable,
  EmptyState,
  ErrorState,
  LoadingSpinner,
  Modal,
  PageHeader,
  Pagination,
  SearchBar,
  SectionCard,
  StatCard,
  SuccessNotification,
} from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const WORKFLOW_STEPS = [
  { num: 1, label: "Select Batch" },
  { num: 2, label: "Review Records" },
  { num: 3, label: "Export Reports" },
  { num: 4, label: "Verify Backup" },
  { num: 5, label: "Purge Mode" },
  { num: 6, label: "Confirm" },
  { num: 7, label: "Result" },
];

const AUDIT_PAGE_SIZE = 15;

export default function DataManagementPanel({ currentUser }) {
  const isAdmin = currentUser?.role === "admin";

  // Storage & Courses
  const [storage, setStorage] = useState(null);
  const [storageLoading, setStorageLoading] = useState(true);
  const [storageError, setStorageError] = useState(null);
  const [courses, setCourses] = useState([]);

  // Stepper state (1..7)
  const [step, setStep] = useState(1);

  // Step 1: Batch Selection
  const [courseId, setCourseId] = useState("");
  const [academicYear, setAcademicYear] = useState("");
  const [division, setDivision] = useState("");
  const [batch, setBatch] = useState("");

  // Step 2: Preview
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // Step 3: Export
  const [showExportModal, setShowExportModal] = useState(false);
  const [exportVisited, setExportVisited] = useState(false);

  // Step 4: Backup
  const [backup, setBackup] = useState(null);
  const [backupLoading, setBackupLoading] = useState(false);
  const [backupError, setBackupError] = useState(null);

  // Step 5 & 6: Purge Operation & Final Confirmation
  const [purgeMode, setPurgeMode] = useState("archive_heavy_storage");
  const [includeShared, setIncludeShared] = useState(false);
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [adminApproved, setAdminApproved] = useState(false);
  const [purging, setPurging] = useState(false);

  // Step 7: Execution Result
  const [executionResult, setExecutionResult] = useState(null);

  // Audit logs
  const [auditLogs, setAuditLogs] = useState([]);
  const [auditFilter, setAuditFilter] = useState("");
  const [auditLoading, setAuditLoading] = useState(true);
  const [auditError, setAuditError] = useState(null);
  const [auditPage, setAuditPage] = useState(1);

  // Persistent Backup Management state
  const [backups, setBackups] = useState([]);
  const [backupsLoading, setBackupsLoading] = useState(true);
  const [backupsError, setBackupsError] = useState(null);
  const [busyBackupId, setBusyBackupId] = useState(null);
  const [detailBackup, setDetailBackup] = useState(null);
  const [requireRestoreForPurge, setRequireRestoreForPurge] = useState(false);
  const [schedulerStatus, setSchedulerStatus] = useState(null);

  // Workflow notifications
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  const loadBackups = useCallback(() => {
    setBackupsLoading(true);
    setBackupsError(null);
    fetchBackups()
      .then((res) => {
        setBackups(res?.items || []);
        setRequireRestoreForPurge(Boolean(res?.require_restore_test_for_purge));
        setSchedulerStatus(res?.scheduler || null);
      })
      .catch((err) => setBackupsError(err.message || "Failed to load persistent backups."))
      .finally(() => setBackupsLoading(false));
  }, []);

  const loadStorageAndCourses = useCallback(() => {
    setStorageLoading(true);
    setStorageError(null);
    Promise.all([fetchStorageReport(), fetchCourses({ status: "" })])
      .then(([rep, courseRows]) => {
        setStorage(rep);
        setCourses(courseRows || []);
      })
      .catch((err) => setStorageError(err.message || "Failed to load database storage report."))
      .finally(() => setStorageLoading(false));
  }, []);

  const loadAuditLogs = useCallback((actionFilter = "") => {
    setAuditLoading(true);
    setAuditError(null);
    fetchAuditLogs({ action: actionFilter, limit: 150 })
      .then((res) => {
        setAuditLogs(res?.items || []);
        setAuditPage(1);
      })
      .catch((err) => setAuditError(err.message || "Failed to load audit logs."))
      .finally(() => setAuditLoading(false));
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    let active = true;
    Promise.resolve().then(() => {
      if (!active) return;
      loadStorageAndCourses();
      loadBackups();
      loadAuditLogs("");
    });
    return () => {
      active = false;
    };
  }, [isAdmin, loadStorageAndCourses, loadBackups, loadAuditLogs]);

  // Dependent filter options derived from actual courses
  const filteredCoursesForMeta = useMemo(() => {
    return courses.filter((c) => {
      if (courseId && String(c.id) !== String(courseId)) return false;
      if (academicYear && (c.academic_year || "") !== academicYear) return false;
      if (division && (c.division || "") !== division) return false;
      return true;
    });
  }, [courses, courseId, academicYear, division]);

  const yearOptions = useMemo(() => {
    const src = courseId ? courses.filter((c) => String(c.id) === String(courseId)) : courses;
    return [...new Set(src.map((c) => c.academic_year).filter(Boolean))].sort();
  }, [courses, courseId]);

  const divisionOptions = useMemo(() => {
    const src = courses.filter((c) => {
      if (courseId && String(c.id) !== String(courseId)) return false;
      if (academicYear && (c.academic_year || "") !== academicYear) return false;
      return true;
    });
    return [...new Set(src.map((c) => c.division).filter(Boolean))].sort();
  }, [courses, courseId, academicYear]);

  const batchOptions = useMemo(() => {
    return [...new Set(filteredCoursesForMeta.map((c) => c.batch).filter(Boolean))].sort();
  }, [filteredCoursesForMeta]);

  const invalidatePreview = () => {
    setPreview(null);
    setConfirmPhrase("");
    setAdminApproved(false);
    setExecutionResult(null);
    setError(null);
  };

  const handleCourseChange = (val) => {
    setCourseId(val);
    if (val) {
      const c = courses.find((row) => String(row.id) === String(val));
      if (c) {
        setAcademicYear(c.academic_year || "");
        setDivision(c.division || "");
        setBatch(c.batch || "");
      }
    }
    invalidatePreview();
  };

  const handleYearChange = (val) => {
    setAcademicYear(val);
    setDivision("");
    setBatch("");
    if (courseId) {
      const c = courses.find((row) => String(row.id) === String(courseId));
      if (c && val && c.academic_year !== val) setCourseId("");
    }
    invalidatePreview();
  };

  const handleDivisionChange = (val) => {
    setDivision(val);
    setBatch("");
    invalidatePreview();
  };

  const handleBatchChange = (val) => {
    setBatch(val);
    invalidatePreview();
  };

  const handleResetFilters = () => {
    setCourseId("");
    setAcademicYear("");
    setDivision("");
    setBatch("");
    setBackup(null);
    setBackupError(null);
    setExportVisited(false);
    setStep(1);
    invalidatePreview();
  };

  const handlePreviewBatch = async () => {
    if (!courseId && !academicYear.trim() && !division.trim() && !batch.trim()) {
      setError("Select at least one filter (Course, Academic Year, Division, or Batch) to preview.");
      return;
    }
    setError(null);
    setNotice(null);
    setPreviewLoading(true);
    try {
      const res = await fetchGraduatedBatchPreview({
        course_id: courseId ? Number(courseId) : undefined,
        academic_year: academicYear.trim() || undefined,
        division: division.trim() || undefined,
        batch: batch.trim() || undefined,
      });
      setPreview(res);
      setConfirmPhrase("");
      setAdminApproved(false);
      setExecutionResult(null);
      setStep(2);
    } catch (err) {
      setError(err.message || "Failed to preview selected batch.");
      setPreview(null);
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleCreateBackup = async () => {
    setError(null);
    setBackupError(null);
    setNotice(null);
    setBackupLoading(true);
    try {
      const res = await createVerifiedBackup();
      if (!res?.verified) {
        throw new Error("Backup was created but failed integrity verification.");
      }
      setBackup(res);
      const sizeKb = ((res.size_bytes || 0) / 1024).toFixed(1);
      setNotice(`Verified database backup created (${res.backup_id}, ${sizeKb} KB).`);
      loadBackups();
      loadAuditLogs(auditFilter);
    } catch (err) {
      setBackup(null);
      setBackupError(err.message || "Backup creation or verification failed.");
    } finally {
      setBackupLoading(false);
    }
  };

  const handleVerifyExistingBackup = async (bid) => {
    setBusyBackupId(bid);
    setBackupsError(null);
    setNotice(null);
    try {
      const rec = await verifyBackupById(bid);
      setNotice(
        rec.verified
          ? `Backup ${bid} passed Level 1 (File Integrity) & Level 2 (Dump Validation).`
          : `Backup ${bid} failed verification: ${(rec.errors || []).join("; ")}`
      );
      loadBackups();
      loadAuditLogs(auditFilter);
    } catch (err) {
      setBackupsError(err.message);
    } finally {
      setBusyBackupId(null);
    }
  };

  const handleTestRestoreBackup = async (bid) => {
    setBusyBackupId(bid);
    setBackupsError(null);
    setNotice(null);
    try {
      const rec = await testRestoreBackup(bid);
      setNotice(
        `Isolated restoration test PASSED for ${bid} (${rec.restore_test_details?.duration_seconds ?? 0}s). Temporary test DB cleaned up; live DB untouched.`
      );
      if (backup?.backup_id === bid) setBackup(rec);
      loadBackups();
      loadAuditLogs(auditFilter);
    } catch (err) {
      setBackupsError(err.message);
      loadBackups();
    } finally {
      setBusyBackupId(null);
    }
  };

  const expectedPhrase =
    purgeMode === "delete_accounts" ? "DELETE GRADUATED BATCH" : "ARCHIVE HEAVY DATA";

  const hasEligibleStudents = Boolean(preview && preview.student_count > 0);
  const backupVerified = Boolean(
    backup &&
      backup.verified &&
      backup.restore_test_status !== "failed" &&
      (!requireRestoreForPurge || backup.restore_test_status === "verified")
  );

  const canNavigateToStep = (targetNum) => {
    if (targetNum === 1) return true;
    if (targetNum === 2) return Boolean(preview);
    if (targetNum === 3) return hasEligibleStudents;
    if (targetNum === 4) return hasEligibleStudents;
    if (targetNum === 5) return hasEligibleStudents && backupVerified;
    if (targetNum === 6) return hasEligibleStudents && backupVerified;
    if (targetNum === 7) return Boolean(executionResult);
    return false;
  };

  const canExecutePurge =
    hasEligibleStudents &&
    backupVerified &&
    adminApproved &&
    confirmPhrase.trim() === expectedPhrase &&
    !purging;

  const handleExecutePurge = async () => {
    if (!canExecutePurge) return;
    setError(null);
    setNotice(null);
    setPurging(true);
    try {
      const res = await executeGraduatedBatchPurge({
        course_id: courseId ? Number(courseId) : null,
        academic_year: academicYear.trim() || null,
        division: division.trim() || null,
        batch: batch.trim() || null,
        mode: purgeMode,
        backup_id: backup.backup_id,
        confirmation_phrase: confirmPhrase.trim(),
        include_shared_course_students: includeShared,
      });
      setExecutionResult(res);
      setStep(7);
      setConfirmPhrase("");
      setAdminApproved(false);
      setNotice(
        res.mode === "delete_accounts"
          ? `Graduated batch permanently purged: ${res.target_student_count} student(s) removed.`
          : `Heavy data archived: ${res.result?.submissions_trimmed ?? 0} submission(s) trimmed, ${res.result?.attachments_cleared ?? 0} attachment(s) cleared.`
      );
      loadStorageAndCourses();
      loadAuditLogs(auditFilter);
    } catch (err) {
      setError(err.message || "Purge operation failed and was rolled back.");
    } finally {
      setPurging(false);
    }
  };

  const auditTotalPages = Math.max(1, Math.ceil(auditLogs.length / AUDIT_PAGE_SIZE));
  const pagedAuditLogs = auditLogs.slice(
    (auditPage - 1) * AUDIT_PAGE_SIZE,
    auditPage * AUDIT_PAGE_SIZE
  );

  if (!isAdmin) {
    return (
      <SectionCard>
        <EmptyState
          icon={ShieldAlert}
          title="Administrator Access Required"
          description="Only administrators can view database storage diagnostics, verify backups, or execute graduated batch purges."
        />
      </SectionCard>
    );
  }

  return (
    <div className="dash">
      <PageHeader
        title="Data Management & Graduated Batch Purge"
        description="Monitor live database storage, export final academic records, create verified backups, and safely archive or purge graduated student batches."
        icon={Database}
        actions={
          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={() => {
              loadStorageAndCourses();
              loadAuditLogs(auditFilter);
            }}
            disabled={storageLoading}
          >
            <RefreshCw size={14} className={storageLoading ? "spin-icon" : ""} /> Refresh All
          </button>
        }
      />

      <SuccessNotification message={notice} onDismiss={() => setNotice(null)} />
      <ErrorState message={error} onDismiss={() => setError(null)} />

      {/* ========================================================= */}
      {/* SECTION 1: DATABASE STORAGE REPORT                        */}
      {/* ========================================================= */}
      <SectionCard
        title="Database Storage Report"
        subtitle={
          storage
            ? `Dialect: ${storage.dialect.toUpperCase()} · ${storage.note}`
            : "Live measurements of tables, submissions, attachments, and reclaimable storage"
        }
        action={
          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={loadStorageAndCourses}
            disabled={storageLoading}
          >
            <RefreshCw size={13} className={storageLoading ? "spin-icon" : ""} /> Refresh Storage
          </button>
        }
      >
        {storageError && <ErrorState message={storageError} onRetry={loadStorageAndCourses} />}

        {storageLoading && !storage ? (
          <LoadingSpinner label="Measuring database storage…" />
        ) : storage ? (
          <>
            <div className="stat-grid" style={{ marginBottom: 16 }}>
              <StatCard
                icon={Database}
                label="Total Database Size"
                value={`${storage.total_db_mb} MB`}
                hint={`${storage.tables?.length || 0} tables measured`}
                color="#2563eb"
              />
              <StatCard
                icon={HardDrive}
                label="Student Submissions Storage"
                value={`${storage.heavy_payloads?.submissions_total_mb ?? ((storage.heavy_payloads?.submissions_code_mb || 0) + (storage.heavy_payloads?.submissions_files_mb || 0)).toFixed(3)} MB`}
                hint={`${storage.counts?.submissions ?? 0} submissions · Code: ${storage.heavy_payloads?.submissions_code_mb ?? 0} MB · Multi-file: ${storage.heavy_payloads?.submissions_files_mb ?? 0} MB`}
                color="#7c3aed"
              />
              <StatCard
                icon={Archive}
                label="Practical Attachments"
                value={`${storage.heavy_payloads?.practical_attachments_mb ?? 0} MB`}
                hint={`${storage.heavy_payloads?.practical_attachments_count ?? 0} stored attachment(s)`}
                color="#0ea5e9"
              />
              <StatCard
                icon={FileSpreadsheet}
                label="Other Large Payloads"
                value={`${storage.heavy_payloads?.other_large_payloads_mb ?? 0} MB`}
                hint={`${storage.heavy_payloads?.problem_datasets_count ?? 0} datasets (${storage.heavy_payloads?.problem_datasets_mb ?? 0} MB) · ${storage.heavy_payloads?.mentor_messages_count ?? 0} AI msgs`}
                color="#64748b"
              />
              <StatCard
                icon={Trash2}
                label="Est. Reclaimable Storage"
                value={`${storage.heavy_payloads?.estimated_reclaimable_mb ?? 0} MB`}
                hint={`${storage.counts?.students ?? 0} students · ${storage.counts?.courses ?? 0} courses`}
                color="#d97706"
              />
            </div>

            {storage.tables && storage.tables.length > 0 ? (
              <DataTable
                maxHeight={260}
                rowKey="table"
                rows={storage.tables}
                columns={[
                  {
                    key: "table",
                    label: "Table Name",
                    render: (t) => <code>{t.table}</code>,
                  },
                  { key: "rows", label: "Rows" },
                  { key: "data_mb", label: "Data (MB)" },
                  { key: "index_mb", label: "Index (MB)" },
                  {
                    key: "total_mb",
                    label: "Total (MB)",
                    render: (t) => <strong>{t.total_mb}</strong>,
                  },
                ]}
              />
            ) : (
              <EmptyState
                icon={Database}
                title="No table metrics found"
                description="The database currently contains no measurable table rows."
              />
            )}
          </>
        ) : (
          <EmptyState
            icon={Database}
            title="Storage report unavailable"
            description="Could not retrieve storage metrics from the database."
            action={
              <button type="button" className="btn btn-outline btn-sm" onClick={loadStorageAndCourses}>
                <RefreshCw size={13} /> Retry
              </button>
            }
          />
        )}
      </SectionCard>

      {/* ========================================================= */}
      {/* SECTION 2: 7-STEP GRADUATED BATCH PURGE WORKFLOW          */}
      {/* ========================================================= */}
      <SectionCard
        title="Graduated Batch Purge Workflow"
        subtitle="Follow each verified step in order. Permanent deletion is strictly blocked until a backup passes SHA-256 verification."
        action={
          step > 1 && (
            <button type="button" className="btn btn-outline btn-sm" onClick={handleResetFilters}>
              Start Over
            </button>
          )
        }
      >
        {/* 7-Step Progress Bar */}
        <div className="stepper-bar" role="tablist" aria-label="Batch purge steps">
          {WORKFLOW_STEPS.map((s) => {
            const isActive = step === s.num;
            const isDone =
              (s.num === 1 && Boolean(preview)) ||
              (s.num === 2 && hasEligibleStudents && step > 2) ||
              (s.num === 3 && exportVisited && step > 3) ||
              (s.num === 4 && backupVerified) ||
              (s.num === 5 && backupVerified && step > 5) ||
              (s.num === 6 && Boolean(executionResult)) ||
              (s.num === 7 && Boolean(executionResult));
            const unlocked = canNavigateToStep(s.num);
            return (
              <button
                key={s.num}
                type="button"
                role="tab"
                aria-selected={isActive}
                className={`stepper-step ${isActive ? "active" : isDone ? "done" : ""}`}
                disabled={!unlocked}
                onClick={() => unlocked && setStep(s.num)}
              >
                <span className="stepper-num">{isDone && !isActive ? "✓" : s.num}</span>
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {s.label}
                </span>
              </button>
            );
          })}
        </div>

        {/* STEP 1: SELECT BATCH */}
        {step === 1 && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>Step 1: Select Graduated Course / Batch</div>
            <p style={{ fontSize: 13, color: "var(--text-muted)", margin: 0 }}>
              Choose a course directly or filter by Academic Year, Division, and Batch. Selecting a course automatically populates its metadata.
            </p>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 12,
                alignItems: "end",
              }}
            >
              <div>
                <label className="form-label" htmlFor="purge-course">Course / Class</label>
                <select
                  id="purge-course"
                  className="form-select"
                  style={{ width: "100%" }}
                  value={courseId}
                  onChange={(e) => handleCourseChange(e.target.value)}
                >
                  <option value="">— Any Course —</option>
                  {courses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.academic_year}
                      {c.division ? ` · Div ${c.division}` : ""}
                      {c.batch ? ` · ${c.batch}` : ""}) [{c.status}]
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="form-label" htmlFor="purge-year">Academic Year</label>
                <select
                  id="purge-year"
                  className="form-select"
                  style={{ width: "100%" }}
                  value={academicYear}
                  onChange={(e) => handleYearChange(e.target.value)}
                >
                  <option value="">— Any Year —</option>
                  {yearOptions.map((y) => (
                    <option key={y} value={y}>{y}</option>
                  ))}
                </select>
              </div>

              <div>
                <label className="form-label" htmlFor="purge-division">Division</label>
                <select
                  id="purge-division"
                  className="form-select"
                  style={{ width: "100%" }}
                  value={division}
                  onChange={(e) => handleDivisionChange(e.target.value)}
                >
                  <option value="">— Any Division —</option>
                  {divisionOptions.map((d) => (
                    <option key={d} value={d}>Division {d}</option>
                  ))}
                </select>
              </div>

              <div>
                <label className="form-label" htmlFor="purge-batch">Batch</label>
                {batchOptions.length > 0 ? (
                  <select
                    id="purge-batch"
                    className="form-select"
                    style={{ width: "100%" }}
                    value={batch}
                    onChange={(e) => handleBatchChange(e.target.value)}
                  >
                    <option value="">— Any Batch —</option>
                    {batchOptions.map((b) => (
                      <option key={b} value={b}>{b}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    id="purge-batch"
                    className="form-input"
                    style={{ width: "100%" }}
                    placeholder="e.g. 2025 or B1"
                    value={batch}
                    onChange={(e) => handleBatchChange(e.target.value)}
                  />
                )}
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <button type="button" className="btn btn-outline btn-sm" onClick={handleResetFilters}>
                Clear Filters
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handlePreviewBatch}
                disabled={previewLoading}
              >
                {previewLoading ? "Scanning Batch…" : "Scan & Review Student Records"}
                <ArrowRight size={15} />
              </button>
            </div>
          </div>
        )}

        {/* STEP 2: REVIEW STUDENT RECORDS */}
        {step === 2 && preview && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <div>
                <div style={{ fontWeight: 700, fontSize: 15 }}>Step 2: Review Matched Student Records</div>
                <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
                  Matched {preview.matched_courses?.length || 0} course(s):{" "}
                  {(preview.matched_courses || [])
                    .map((c) => `${c.name} (${c.academic_year}${c.division ? ` · Div ${c.division}` : ""}${c.batch ? ` · ${c.batch}` : ""})`)
                    .join(", ") || "None"}
                </div>
              </div>
              <button type="button" className="btn btn-outline btn-sm" onClick={handlePreviewBatch} disabled={previewLoading}>
                <RefreshCw size={13} /> Refresh Preview
              </button>
            </div>

            <div className="stat-grid">
              <StatCard
                icon={Users}
                label="Matched Students"
                value={preview.student_count}
                hint={`${preview.eligible_delete_count ?? preview.student_count} eligible · ${preview.protected_shared_count ?? (preview.shared_other_course_student_ids?.length || 0)} in other active courses`}
                color="#2563eb"
              />
              <StatCard
                icon={HardDrive}
                label="Submissions & Attachments"
                value={preview.dependent_counts?.submissions ?? 0}
                hint={`${preview.dependent_counts?.practical_attachments ?? 0} practical attachments · ${preview.dependent_counts?.submission_results ?? 0} test results`}
                color="#7c3aed"
              />
              <StatCard
                icon={Archive}
                label="Academic Records"
                value={
                  (preview.dependent_counts?.assignment_records || 0) +
                  (preview.dependent_counts?.practical_records || 0) +
                  (preview.dependent_counts?.coding_test_records || 0)
                }
                hint={`Assignments: ${preview.dependent_counts?.assignment_records || 0} · Practicals: ${preview.dependent_counts?.practical_records || 0} · Tests: ${preview.dependent_counts?.coding_test_records || 0}`}
                color="#0ea5e9"
              />
              <StatCard
                icon={Trash2}
                label="Est. Reclaimable Storage"
                value={`${preview.estimated_reclaimable_mb} MB`}
                hint="Source code, multi-file JSON & attachments"
                color="#d97706"
              />
            </div>

            {(preview.shared_other_course_student_ids?.length || 0) > 0 && (
              <div className="alert-banner warning">
                <div className="alert-banner-content">
                  <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 1 }} />
                  <span>
                    <strong>{preview.shared_other_course_student_ids.length} student(s)</strong> are also enrolled in other active courses. Option 1 (Permanent Deletion) automatically skips them to protect active classes.
                  </span>
                </div>
              </div>
            )}

            {preview.student_count === 0 ? (
              <EmptyState
                icon={Users}
                title="No students matched this batch"
                description="Adjust your Course, Academic Year, Division, or Batch filters in Step 1."
                action={
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => setStep(1)}>
                    <ArrowLeft size={14} /> Back to Step 1
                  </button>
                }
              />
            ) : (
              <>
                <DataTable
                  maxHeight={260}
                  rowKey="id"
                  rows={preview.students}
                  columns={[
                    {
                      key: "roll_number",
                      label: "Roll No.",
                      render: (s) => (
                        <code style={{ fontWeight: 600 }}>
                          {s.roll_number || `STU-${String(s.id).padStart(4, "0")}`}
                        </code>
                      ),
                    },
                    {
                      key: "name",
                      label: "Student Name",
                      render: (s) => <strong>{s.name}</strong>,
                    },
                    {
                      key: "email",
                      label: "Email",
                      render: (s) => <span style={{ fontSize: 12.5 }}>{s.email}</span>,
                    },
                    {
                      key: "xp",
                      label: "XP",
                      render: (s) => <span>{s.xp ?? 0} XP</span>,
                    },
                    {
                      key: "shared",
                      label: "Other Active Courses",
                      render: (s) =>
                        (preview.shared_other_course_student_ids || []).includes(s.id) ? (
                          <span className="badge badge-medium">Protected (Active elsewhere)</span>
                        ) : (
                          <span className="badge badge-easy">Eligible</span>
                        ),
                    },
                  ]}
                />

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                  <button type="button" className="btn btn-outline" onClick={() => setStep(1)}>
                    <ArrowLeft size={14} /> Back: Select Batch
                  </button>
                  <button type="button" className="btn btn-primary" onClick={() => setStep(3)}>
                    Continue to Step 3: Export Reports <ArrowRight size={14} />
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {/* STEP 3: EXPORT ACADEMIC REPORTS */}
        {step === 3 && preview && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>Step 3: Export Academic Reports</div>
            <p style={{ fontSize: 13.5, color: "var(--text-muted)", margin: 0 }}>
              Before modifying or deleting any graduated batch data, export final marks, attendance/completion sheets, and academic summaries in Excel, CSV, PDF, or DOCX format.
            </p>

            <div
              style={{
                padding: 18,
                borderRadius: 10,
                border: "1px solid var(--border-light)",
                background: "var(--bg-app)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 12,
              }}
            >
              <div>
                <div style={{ fontWeight: 700, fontSize: 14 }}>
                  Academic Report Bundle ({preview.student_count} students)
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 2 }}>
                  Includes Excel (.xlsx), CSV, PDF, and Word (.docx) exports for{" "}
                  {courseId
                    ? courses.find((c) => String(c.id) === String(courseId))?.name || "Selected Course"
                    : "Matched Courses"}.
                </div>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  setExportVisited(true);
                  setShowExportModal(true);
                }}
              >
                <Download size={15} /> Open Report Exporter (Excel / CSV / PDF / DOCX)
              </button>
            </div>

            {exportVisited && (
              <div className="alert-banner success">
                <div className="alert-banner-content">
                  <CheckCircle2 size={16} />
                  <span>Report export opened. You can re-export anytime or continue to Step 4 to create a verified backup.</span>
                </div>
              </div>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <button type="button" className="btn btn-outline" onClick={() => setStep(2)}>
                <ArrowLeft size={14} /> Back: Review Records
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  setExportVisited(true);
                  setStep(4);
                }}
              >
                Continue to Step 4: Create &amp; Verify Backup <ArrowRight size={14} />
              </button>
            </div>
          </div>
        )}

        {/* STEP 4: CREATE AND VERIFY BACKUP */}
        {step === 4 && preview && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>Step 4: Create &amp; Verify Database Backup</div>
            <p style={{ fontSize: 13.5, color: "var(--text-muted)", margin: 0 }}>
              A verified, SHA-256 checksummed database backup is strictly required before Step 5 can unlock. Backups expire after 120 minutes.
            </p>

            {backupError && (
              <ErrorState
                message={`Backup verification failed: ${backupError}. Permanent deletion remains locked until a backup succeeds.`}
                onRetry={handleCreateBackup}
              />
            )}

            {backup ? (
              <div
                style={{
                  padding: 16,
                  borderRadius: 10,
                  background: "#f0fdf4",
                  border: "1px solid #86efac",
                  color: "#14532d",
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 14.5 }}>
                  <ShieldCheck size={18} />
                  <span>Backup Created &amp; Verified</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 10, fontSize: 12.5 }}>
                  <div><strong>Reference / File:</strong> <code>{backup.backup_id}</code></div>
                  <div><strong>Size:</strong> {((backup.size_bytes || 0) / 1024).toFixed(1)} KB ({backup.mode})</div>
                  <div><strong>Created:</strong> {formatDate(backup.created_at, true)}</div>
                  <div><strong>Valid Until:</strong> {backup.expires_at ? formatDate(backup.expires_at, true) : "120 mins"}</div>
                  <div><strong>File Integrity (L1):</strong> {backup.file_integrity_status || "verified"}</div>
                  <div><strong>Dump Validation (L2):</strong> {backup.dump_validation_status || "verified"}</div>
                  <div>
                    <strong>Restoration Test (L3):</strong>{" "}
                    {backup.restore_test_status === "verified"
                      ? "Verified"
                      : backup.restore_test_status === "failed"
                      ? "Failed"
                      : "Not Yet Tested"}
                  </div>
                  <div><strong>SHA-256:</strong> <code>{String(backup.sha256 || "").slice(0, 18)}…</code></div>
                </div>
                {backup.fallback_reason && (
                  <div style={{ fontSize: 12, color: "#166534" }}>
                    Note: Native <code>mysqldump</code> unavailable ({backup.fallback_reason}); verified JSON snapshot archive used.
                  </div>
                )}
              </div>
            ) : (
              <div
                style={{
                  padding: 18,
                  borderRadius: 10,
                  border: "1px dashed var(--border-subtle)",
                  background: "var(--bg-app)",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14 }}>No verified backup created yet</div>
                  <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                    Click below to generate a gzipped backup and verify its SHA-256 checksum.
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleCreateBackup}
                  disabled={backupLoading}
                >
                  <ShieldCheck size={15} /> {backupLoading ? "Creating & Verifying Backup…" : "Create & Verify Backup"}
                </button>
              </div>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <div style={{ display: "flex", gap: 8 }}>
                <button type="button" className="btn btn-outline" onClick={() => setStep(3)}>
                  <ArrowLeft size={14} /> Back: Export Reports
                </button>
                {backup && (
                  <button type="button" className="btn btn-outline" onClick={handleCreateBackup} disabled={backupLoading}>
                    <RefreshCw size={14} /> Re-run Backup
                  </button>
                )}
              </div>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!backupVerified}
                onClick={() => setStep(5)}
              >
                Continue to Step 5: Select Purge Operation <ArrowRight size={14} />
              </button>
            </div>
          </div>
        )}

        {/* STEP 5: SELECT PURGE OPERATION */}
        {step === 5 && preview && backupVerified && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>Step 5: Select Purge Operation</div>
            <p style={{ fontSize: 13.5, color: "var(--text-muted)", margin: 0 }}>
              Choose whether to archive heavy payloads while preserving marks and XP, or permanently delete eligible student accounts.
            </p>

            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 14 }}>
              <label
                style={{
                  padding: 16,
                  borderRadius: 12,
                  border: purgeMode === "archive_heavy_storage" ? "2px solid #d97706" : "1px solid var(--border-light)",
                  background: purgeMode === "archive_heavy_storage" ? "#fffbeb" : "var(--bg-card)",
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <input
                    type="radio"
                    name="purgeMode"
                    checked={purgeMode === "archive_heavy_storage"}
                    onChange={() => {
                      setPurgeMode("archive_heavy_storage");
                      setConfirmPhrase("");
                      setAdminApproved(false);
                    }}
                  />
                  <Archive size={16} color="#d97706" />
                  <strong style={{ fontSize: 14 }}>Option 2: Archive Heavy Data (Recommended)</strong>
                </div>
                <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: 0 }}>
                  Archives the matched course/batch and clears source-code bodies, multi-file JSON, and Base64 practical attachments. <strong>Preserves student accounts, marks, XP, and evaluation summaries.</strong>
                </p>
              </label>

              <label
                style={{
                  padding: 16,
                  borderRadius: 12,
                  border: purgeMode === "delete_accounts" ? "2px solid #dc2626" : "1px solid var(--border-light)",
                  background: purgeMode === "delete_accounts" ? "#fef2f2" : "var(--bg-card)",
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <input
                    type="radio"
                    name="purgeMode"
                    checked={purgeMode === "delete_accounts"}
                    onChange={() => {
                      setPurgeMode("delete_accounts");
                      setConfirmPhrase("");
                      setAdminApproved(false);
                    }}
                  />
                  <Trash2 size={16} color="#dc2626" />
                  <strong style={{ fontSize: 14, color: "#991b1b" }}>Option 1: Permanently Delete Student Records</strong>
                </div>
                <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: 0 }}>
                  Irreversibly deletes eligible student accounts and all dependent student records in transactional FK order. <strong>Shared question banks, teachers, and admins are never deleted.</strong>
                </p>
              </label>
            </div>

            {purgeMode === "delete_accounts" && (preview.shared_other_course_student_ids?.length || 0) > 0 && (
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "#991b1b" }}>
                <input
                  type="checkbox"
                  checked={includeShared}
                  onChange={(e) => setIncludeShared(e.target.checked)}
                />
                Override protection and also delete {preview.shared_other_course_student_ids.length} student(s) enrolled in other active courses (not recommended)
              </label>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <button type="button" className="btn btn-outline" onClick={() => setStep(4)}>
                <ArrowLeft size={14} /> Back: Verify Backup
              </button>
              <button type="button" className="btn btn-primary" onClick={() => setStep(6)}>
                Continue to Step 6: Final Confirmation <ArrowRight size={14} />
              </button>
            </div>
          </div>
        )}

        {/* STEP 6: FINAL CONFIRMATION */}
        {step === 6 && preview && backupVerified && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ fontWeight: 700, fontSize: 15, color: purgeMode === "delete_accounts" ? "#991b1b" : "#92400e", display: "flex", alignItems: "center", gap: 8 }}>
              <ShieldAlert size={18} />
              Step 6: Final Confirmation &amp; Administrator Approval
            </div>

            <div
              style={{
                padding: 16,
                borderRadius: 10,
                border: purgeMode === "delete_accounts" ? "1px solid #fca5a5" : "1px solid #fde68a",
                background: purgeMode === "delete_accounts" ? "#fef2f2" : "#fffbeb",
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
                gap: 14,
                fontSize: 13,
              }}
            >
              <div>
                <div style={{ fontWeight: 700, marginBottom: 6 }}>Will Be Removed / Cleared</div>
                <ul style={{ margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 4 }}>
                  {purgeMode === "delete_accounts" ? (
                    <>
                      <li>
                        <strong>
                          {includeShared
                            ? preview.student_count
                            : preview.eligible_delete_count ?? preview.student_count}
                        </strong>{" "}
                        student account(s) permanently deleted
                      </li>
                      <li><strong>{preview.dependent_counts?.submissions || 0}</strong> code submissions &amp; results</li>
                      <li><strong>{preview.dependent_counts?.practical_attachments || 0}</strong> practical attachments</li>
                      <li>Est. reclaimable storage: <strong>{preview.estimated_reclaimable_mb} MB</strong></li>
                    </>
                  ) : (
                    <>
                      <li>Code &amp; multi-file payloads for <strong>{preview.dependent_counts?.submissions || 0}</strong> submission(s)</li>
                      <li><strong>{preview.dependent_counts?.practical_attachments || 0}</strong> Base64 practical attachment(s)</li>
                      <li>Matched course(s) marked as <strong>Archived</strong></li>
                      <li>Est. reclaimable storage: <strong>{preview.estimated_reclaimable_mb} MB</strong></li>
                    </>
                  )}
                </ul>
              </div>
              <div>
                <div style={{ fontWeight: 700, marginBottom: 6 }}>Will Be Retained &amp; Protected</div>
                <ul style={{ margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 4 }}>
                  <li>All Teachers, Administrators &amp; shared Question Bank problems</li>
                  <li>Verified backup: <code>{backup.backup_id}</code></li>
                  {purgeMode === "delete_accounts" ? (
                    <li>
                      {!includeShared && (preview.shared_other_course_student_ids?.length || 0) > 0
                        ? `${preview.shared_other_course_student_ids.length} shared-course student(s) protected`
                        : "Unrelated active courses & students untouched"}
                    </li>
                  ) : (
                    <li>All {preview.student_count} student accounts, marks, XP &amp; evaluation summaries</li>
                  )}
                </ul>
              </div>
            </div>

            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5, fontWeight: 600, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={adminApproved}
                onChange={(e) => setAdminApproved(e.target.checked)}
              />
              I confirm as Administrator that I have reviewed the student records, exported reports, and verified backup <code>{backup.backup_id}</code>.
            </label>

            <div>
              <label className="form-label" htmlFor="confirm-purge-phrase" style={{ display: "block", marginBottom: 6 }}>
                Type exact confirmation phrase: <code>{expectedPhrase}</code>
              </label>
              <input
                id="confirm-purge-phrase"
                className="form-input"
                style={{ width: "100%", maxWidth: 360, fontFamily: "var(--font-mono)" }}
                placeholder={expectedPhrase}
                value={confirmPhrase}
                onChange={(e) => setConfirmPhrase(e.target.value)}
                autoComplete="off"
              />
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <button type="button" className="btn btn-outline" onClick={() => setStep(5)} disabled={purging}>
                <ArrowLeft size={14} /> Back: Select Purge Mode
              </button>
              <button
                type="button"
                className={purgeMode === "delete_accounts" ? "btn btn-danger" : "btn btn-warning"}
                disabled={!canExecutePurge}
                onClick={handleExecutePurge}
              >
                {purgeMode === "delete_accounts" ? <Trash2 size={15} /> : <Archive size={15} />}
                {purging
                  ? "Executing Operation…"
                  : purgeMode === "delete_accounts"
                  ? "Execute Permanent Batch Purge"
                  : "Execute Heavy Data Archive"}
              </button>
            </div>
          </div>
        )}

        {/* STEP 7: EXECUTION RESULT */}
        {step === 7 && executionResult && (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="alert-banner success">
              <div className="alert-banner-content">
                <CheckCircle2 size={20} style={{ flexShrink: 0 }} />
                <div>
                  <strong>
                    Step 7: {executionResult.mode === "delete_accounts" ? "Permanent Batch Purge Completed" : "Heavy Data Archive Completed"}
                  </strong>
                  <div style={{ fontSize: 12.5, marginTop: 2 }}>
                    Status: <strong>{executionResult.status || "completed"}</strong> · Backup Reference:{" "}
                    <code>{executionResult.backup_id}</code>
                  </div>
                </div>
              </div>
            </div>

            <div className="stat-grid">
              <StatCard
                icon={Users}
                label="Students Processed"
                value={executionResult.target_student_count ?? 0}
                hint={
                  (executionResult.skipped_shared_student_ids?.length || 0) > 0
                    ? `${executionResult.skipped_shared_student_ids.length} shared-course student(s) protected`
                    : "All eligible matched students"
                }
                color="#2563eb"
              />
              <StatCard
                icon={Trash2}
                label="Records Removed / Cleared"
                value={executionResult.records_removed ?? executionResult.result?.total_records_removed ?? 0}
                hint={
                  executionResult.mode === "archive_heavy_storage"
                    ? `${executionResult.result?.submissions_trimmed ?? 0} submissions · ${executionResult.result?.attachments_cleared ?? 0} attachments`
                    : `${executionResult.result?.users ?? 0} accounts · ${executionResult.result?.submissions ?? 0} submissions`
                }
                color="#dc2626"
              />
              <StatCard
                icon={ShieldCheck}
                label="Records Retained"
                value={executionResult.records_retained ?? executionResult.result?.records_retained ?? 0}
                hint={
                  executionResult.mode === "archive_heavy_storage"
                    ? "Student accounts, marks & XP preserved"
                    : "Shared-course students & question bank preserved"
                }
                color="#16a34a"
              />
              <StatCard
                icon={HardDrive}
                label="Storage Reclaimed"
                value={`${executionResult.reclaimed_mb ?? executionResult.result?.reclaimed_mb ?? 0} MB`}
                hint="Verified payload reduction"
                color="#d97706"
              />
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
              <button type="button" className="btn btn-primary" onClick={handleResetFilters}>
                Start Another Batch Workflow
              </button>
            </div>
          </div>
        )}
      </SectionCard>

      {/* ========================================================= */}
      {/* SECTION 2B: PERSISTENT BACKUP MANAGEMENT                  */}
      {/* ========================================================= */}
      <SectionCard
        title={`Backup Management (${backups.length})`}
        subtitle="Persistent database backups stored in /backups (Docker named volume codeclan_backups). File Integrity, Dump Validation, and Isolated Restoration Tests are tracked separately."
        action={
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={loadBackups}
              disabled={backupsLoading}
            >
              <RefreshCw size={13} className={backupsLoading ? "spin-icon" : ""} /> Refresh
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={handleCreateBackup}
              disabled={backupLoading}
            >
              <ShieldCheck size={13} /> {backupLoading ? "Creating Backup…" : "Create Backup"}
            </button>
          </div>
        }
      >
        {backupsError && <ErrorState message={backupsError} onRetry={loadBackups} onDismiss={() => setBackupsError(null)} />}

        {schedulerStatus && (
          <div
            className={`alert-banner ${schedulerStatus.last_run_status === "failed" ? "error" : "info"}`}
            style={{ marginBottom: 14 }}
          >
            <div className="alert-banner-content">
              <ShieldCheck size={17} style={{ flexShrink: 0, marginTop: 1 }} />
              <div style={{ fontSize: 12.5 }}>
                <strong>Daily Backup Scheduler:</strong>{" "}
                {schedulerStatus.enabled ? `Active (${schedulerStatus.schedule_time})` : "Disabled"} ·{" "}
                Next run: <strong>{schedulerStatus.next_scheduled_run}</strong> · Last status:{" "}
                <strong>{schedulerStatus.last_run_status}</strong>
                {schedulerStatus.last_run_at ? ` (${formatDate(schedulerStatus.last_run_at, true)})` : ""}
                {requireRestoreForPurge && (
                  <span style={{ marginLeft: 8 }} className="badge badge-medium">
                    Strict Mode: Level-3 Restore Test Required for Purge
                  </span>
                )}
                {schedulerStatus.last_error && (
                  <div style={{ color: "#991b1b", marginTop: 4 }}>Last error: {schedulerStatus.last_error}</div>
                )}
              </div>
            </div>
          </div>
        )}

        <DataTable
          loading={backupsLoading && backups.length === 0}
          rows={backups}
          rowKey="backup_id"
          emptyMessage="No database backups found in /backups yet. Click 'Create Backup' to generate your first verified MySQL dump."
          columns={[
            {
              key: "filename",
              label: "Backup ID / Filename",
              render: (b) => (
                <div>
                  <code style={{ fontWeight: 600 }}>{b.filename}</code>
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {b.storage_location} · {b.database_id}
                  </div>
                </div>
              ),
            },
            {
              key: "created_at",
              label: "Created At",
              cellStyle: { fontSize: 12, whiteSpace: "nowrap" },
              render: (b) => formatDate(b.created_at, true),
            },
            {
              key: "size_bytes",
              label: "File Size",
              render: (b) => `${((b.size_bytes || 0) / 1024).toFixed(1)} KB`,
            },
            {
              key: "file_integrity_status",
              label: "File Integrity",
              render: (b) => (
                <span className={`badge ${b.file_integrity_status === "verified" ? "badge-easy" : "badge-hard"}`}>
                  {b.file_integrity_status === "verified" ? "Verified" : "Failed"}
                </span>
              ),
            },
            {
              key: "dump_validation_status",
              label: "Dump Validation",
              render: (b) => (
                <span className={`badge ${b.dump_validation_status === "verified" ? "badge-easy" : "badge-hard"}`}>
                  {b.dump_validation_status === "verified" ? "Verified" : "Failed"}
                </span>
              ),
            },
            {
              key: "restore_test_status",
              label: "Restore Test",
              render: (b) => (
                <span
                  className={`badge ${
                    b.restore_test_status === "verified"
                      ? "badge-easy"
                      : b.restore_test_status === "failed"
                      ? "badge-hard"
                      : "badge-medium"
                  }`}
                >
                  {b.restore_test_status === "verified"
                    ? "Verified"
                    : b.restore_test_status === "failed"
                    ? "Failed"
                    : "Not Yet Tested"}
                </span>
              ),
            },
            {
              key: "offsite_status",
              label: "Off-Server",
              render: (b) => (
                <span
                  className={`badge ${
                    b.offsite_status === "verified"
                      ? "badge-easy"
                      : b.offsite_status === "failed"
                      ? "badge-hard"
                      : "badge-medium"
                  }`}
                  title={b.offsite_error || b.offsite_destination || "Off-server storage not configured"}
                >
                  {b.offsite_status === "verified"
                    ? "Verified"
                    : b.offsite_status === "failed"
                    ? "Failed"
                    : "Not Configured"}
                </span>
              ),
            },
            {
              key: "actions",
              label: "Actions",
              render: (b) => (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    disabled={busyBackupId === b.backup_id}
                    onClick={() => handleVerifyExistingBackup(b.backup_id)}
                  >
                    Verify
                  </button>
                  {b.filename.endsWith(".sql.gz") && (
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      disabled={busyBackupId === b.backup_id}
                      onClick={() => handleTestRestoreBackup(b.backup_id)}
                      title="Restore into an isolated temporary MySQL DB and verify schema/counts (live DB untouched)"
                    >
                      {busyBackupId === b.backup_id ? "Testing…" : "Test Restore"}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={() => setDetailBackup(b)}
                  >
                    <Eye size={13} /> Details
                  </button>
                </div>
              ),
            },
          ]}
        />
      </SectionCard>

      {detailBackup && (
        <Modal
          title={`Backup Details: ${detailBackup.filename}`}
          icon={<ShieldCheck size={18} color="#2563eb" />}
          onClose={() => setDetailBackup(null)}
          maxWidth={600}
        >
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, fontSize: 13 }}>
            <div><strong>Backup ID:</strong> <code>{detailBackup.backup_id}</code></div>
            <div><strong>Database ID:</strong> <code>{detailBackup.database_id}</code></div>
            <div><strong>Created At:</strong> {formatDate(detailBackup.created_at, true)}</div>
            <div><strong>File Size:</strong> {((detailBackup.size_bytes || 0) / 1024).toFixed(1)} KB</div>
            <div><strong>Storage:</strong> <code>{detailBackup.storage_location}</code></div>
            <div><strong>Format:</strong> <code>{detailBackup.format}</code></div>
            <div><strong>File Integrity (L1):</strong> {detailBackup.file_integrity_status}</div>
            <div><strong>Dump Validation (L2):</strong> {detailBackup.dump_validation_status}</div>
            <div><strong>Restore Test (L3):</strong> {detailBackup.restore_test_status}</div>
            <div><strong>Restore Tested At:</strong> {detailBackup.restore_tested_at ? formatDate(detailBackup.restore_tested_at, true) : "Not yet tested"}</div>
          </div>
          <div style={{ fontSize: 12 }}>
            <strong>SHA-256:</strong> <code style={{ wordBreak: "break-all" }}>{detailBackup.sha256 || "—"}</code>
          </div>
          {detailBackup.restore_test_details && (
            <div style={{ padding: 10, borderRadius: 8, background: "var(--bg-app)", border: "1px solid var(--border-light)", fontSize: 12 }}>
              <strong>Isolated Restoration Test Details:</strong>
              <pre style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", fontFamily: "var(--font-mono)" }}>
                {JSON.stringify(detailBackup.restore_test_details, null, 2)}
              </pre>
            </div>
          )}
          {detailBackup.errors && detailBackup.errors.length > 0 && (
            <ErrorState message={detailBackup.errors.join("; ")} />
          )}
        </Modal>
      )}

      {/* ========================================================= */}
      {/* SECTION 3: PERSISTENT AUDIT LOGS                          */}
      {/* ========================================================= */}
      <SectionCard
        title={`Security & Deletion Audit Logs (${auditLogs.length})`}
        subtitle="Append-only administrative trail for backups, purges, deletions, and academic changes"
        action={
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <SearchBar
              value={auditFilter}
              onChange={(val) => {
                setAuditFilter(val);
                loadAuditLogs(val);
              }}
              placeholder="Filter action (e.g. purge, backup)"
              ariaLabel="Filter audit logs by action"
              width={230}
            />
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => loadAuditLogs(auditFilter)}
              disabled={auditLoading}
            >
              <RefreshCw size={13} className={auditLoading ? "spin-icon" : ""} /> Refresh
            </button>
          </div>
        }
      >
        {auditError && <ErrorState message={auditError} onRetry={() => loadAuditLogs(auditFilter)} />}

        <DataTable
          loading={auditLoading && auditLogs.length === 0}
          rows={pagedAuditLogs}
          rowKey="id"
          emptyMessage="No audit entries recorded yet."
          columns={[
            {
              key: "created_at",
              label: "Timestamp",
              cellStyle: { fontSize: 12, whiteSpace: "nowrap" },
              render: (log) => (log.created_at ? formatDate(log.created_at, true) : "—"),
            },
            {
              key: "action",
              label: "Action",
              render: (log) => <code>{log.action}</code>,
            },
            {
              key: "actor",
              label: "Performed By",
              cellStyle: { fontSize: 12.5 },
              render: (log) => (
                <>
                  {log.actor_name || (log.actor_id ? `User #${log.actor_id}` : "System")}
                  {log.actor_role ? ` (${log.actor_role})` : ""}
                </>
              ),
            },
            {
              key: "target_id",
              label: "Target",
              cellStyle: { fontSize: 12 },
              render: (log) => <code>{log.target_id || "—"}</code>,
            },
            {
              key: "outcome",
              label: "Status",
              render: (log) => {
                const ok = log.outcome === "success" || log.outcome === "ok";
                return (
                  <span className={`badge ${ok ? "badge-easy" : "badge-hard"}`}>
                    {log.outcome}
                  </span>
                );
              },
            },
            {
              key: "details",
              label: "Details",
              cellStyle: { fontSize: 11.5, maxWidth: 340, wordBreak: "break-word", color: "var(--text-muted)" },
              render: (log) =>
                log.details && typeof log.details === "object" && Object.keys(log.details).length > 0
                  ? Object.entries(log.details)
                      .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`)
                      .join(" · ")
                  : log.details || "—",
            },
          ]}
        />

        <Pagination
          page={auditPage}
          totalPages={auditTotalPages}
          totalItems={auditLogs.length}
          pageSize={AUDIT_PAGE_SIZE}
          onPageChange={setAuditPage}
        />
      </SectionCard>

      {showExportModal && (
        <ExportReportsModal
          scope={courseId ? "course" : "class"}
          courseId={courseId ? Number(courseId) : null}
          courseName={
            courseId
              ? courses.find((c) => String(c.id) === String(courseId))?.name || "Selected Batch"
              : "Graduated Batch Export"
          }
          onClose={() => setShowExportModal(false)}
        />
      )}
    </div>
  );
}
