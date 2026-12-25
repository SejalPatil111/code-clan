import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  ArrowRight,
  Building2,
  CheckCircle2,
  Download,
  Eye,
  HardDrive,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Users,
} from "lucide-react";
import {
  archiveAdminClan,
  createVerifiedBackup,
  executePermanentClanDeletion,
  exportClanAcademicReport,
  fetchAdminClans,
  fetchClanDeletionPreview,
} from "../api";
import CourseDetail from "./CourseDetail";
import {
  ConfirmationModal,
  DataTable,
  EmptyState,
  ErrorState,
  FilterDropdown,
  LoadingSpinner,
  Modal,
  PageHeader,
  SearchBar,
  SectionCard,
  StatCard,
  SuccessNotification,
} from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const DELETE_PHRASE = "DELETE ENTIRE CLAN";

const WIZARD_STEPS = [
  { num: 1, label: "Review Impact" },
  { num: 2, label: "Download Reports" },
  { num: 3, label: "Verify Backup" },
  { num: 4, label: "Confirm Delete" },
  { num: 5, label: "Result" },
];

/**
 * Admin-only Clan Management & Permanent Clan Deletion Workflow.
 */
export default function ClanManagementPanel({ currentUser, onNavigate }) {
  const isAdmin = currentUser?.role === "admin";

  const [clans, setClans] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  // Filters
  const [search, setSearch] = useState("");
  const [yearFilter, setYearFilter] = useState("");
  const [divisionFilter, setDivisionFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  // View Clan detail
  const [viewingClanId, setViewingClanId] = useState(null);

  // Archive confirm modal
  const [archiveTarget, setArchiveTarget] = useState(null);
  const [archiving, setArchiving] = useState(false);

  // Permanent Clan Deletion Wizard state
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [wizardStep, setWizardStep] = useState(1);
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [exportFormat, setExportFormat] = useState("xlsx");
  const [exporting, setExporting] = useState(false);
  const [exportInfo, setExportInfo] = useState(null); // { exportRef, filename, exportedAt }
  const [backup, setBackup] = useState(null);
  const [backupLoading, setBackupLoading] = useState(false);
  const [backupError, setBackupError] = useState(null);
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [adminApproved, setAdminApproved] = useState(false);
  const [includeShared, setIncludeShared] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteResult, setDeleteResult] = useState(null);
  const [wizardError, setWizardError] = useState(null);

  const loadClans = useCallback(() => {
    setLoading(true);
    setError(null);
    fetchAdminClans({
      search,
      academic_year: yearFilter,
      division: divisionFilter,
      status: statusFilter,
    })
      .then((rows) => setClans(rows || []))
      .catch((err) => setError(err.message || "Failed to load clans."))
      .finally(() => setLoading(false));
  }, [search, yearFilter, divisionFilter, statusFilter]);

  useEffect(() => {
    if (!isAdmin) return;
    let active = true;
    Promise.resolve().then(() => {
      if (active) loadClans();
    });
    return () => {
      active = false;
    };
  }, [isAdmin, loadClans]);

  const uniqueYears = useMemo(
    () => [...new Set(clans.map((c) => c.academic_year).filter(Boolean))].sort(),
    [clans]
  );
  const uniqueDivisions = useMemo(
    () => [...new Set(clans.map((c) => c.division).filter(Boolean))].sort(),
    [clans]
  );

  const openDeleteWizard = async (clan) => {
    setDeleteTarget(clan);
    setWizardStep(1);
    setPreview(null);
    setExportInfo(null);
    setBackup(null);
    setBackupError(null);
    setConfirmPhrase("");
    setAdminApproved(false);
    setIncludeShared(false);
    setDeleteResult(null);
    setWizardError(null);
    setPreviewLoading(true);
    try {
      const res = await fetchClanDeletionPreview(clan.id);
      setPreview(res);
    } catch (err) {
      setWizardError(err.message || "Failed to load clan deletion preview.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleArchiveConfirm = async () => {
    if (!archiveTarget) return;
    setArchiving(true);
    setError(null);
    try {
      await archiveAdminClan(archiveTarget.id);
      setNotice(`Clan "${archiveTarget.name}" has been archived.`);
      setArchiveTarget(null);
      loadClans();
    } catch (err) {
      setError(err.message);
      setArchiveTarget(null);
    } finally {
      setArchiving(false);
    }
  };

  const handleDownloadReport = async () => {
    if (!deleteTarget) return;
    setExporting(true);
    setWizardError(null);
    try {
      const res = await exportClanAcademicReport(deleteTarget.id, exportFormat);
      setExportInfo({
        exportRef: res.exportRef,
        filename: res.filename,
        exportedAt: new Date().toISOString(),
      });
    } catch (err) {
      setWizardError(err.message || "Failed to generate clan academic report.");
    } finally {
      setExporting(false);
    }
  };

  const handleCreateBackup = async () => {
    setBackupLoading(true);
    setBackupError(null);
    setWizardError(null);
    try {
      const res = await createVerifiedBackup();
      if (!res?.verified) {
        throw new Error("Backup failed verification.");
      }
      setBackup(res);
    } catch (err) {
      setBackup(null);
      setBackupError(err.message || "Backup creation or verification failed.");
    } finally {
      setBackupLoading(false);
    }
  };

  const canExecuteDelete =
    Boolean(deleteTarget && preview && exportInfo?.exportRef && backup?.verified) &&
    adminApproved &&
    confirmPhrase.trim() === DELETE_PHRASE &&
    !deleting;

  const handleExecuteDelete = async () => {
    if (!canExecuteDelete) return;
    setDeleting(true);
    setWizardError(null);
    try {
      const res = await executePermanentClanDeletion(deleteTarget.id, {
        backup_id: backup.backup_id,
        report_export_ref: exportInfo.exportRef,
        confirmation_phrase: confirmPhrase.trim(),
        include_shared_students: includeShared,
      });
      setDeleteResult(res);
      setWizardStep(5);
      setNotice(`Clan "${res.clan_name}" permanently deleted (${res.student_accounts_deleted} student account(s) removed).`);
      loadClans();
    } catch (err) {
      setWizardError(err.message || "Permanent clan deletion failed and was rolled back.");
    } finally {
      setDeleting(false);
    }
  };

  if (!isAdmin) {
    return (
      <SectionCard>
        <EmptyState
          icon={ShieldAlert}
          title="Administrator Access Required"
          description="Only administrators can manage clans or permanently delete graduated clans."
        />
      </SectionCard>
    );
  }

  if (viewingClanId) {
    return (
      <CourseDetail
        courseId={viewingClanId}
        currentUser={currentUser}
        allCourses={clans}
        onBack={() => {
          setViewingClanId(null);
          loadClans();
        }}
        onNavigate={onNavigate}
      />
    );
  }

  return (
    <div className="dash">
      <PageHeader
        title={`Clan Management (${clans.length})`}
        description="Inspect all department clans, monitor student counts and database storage per clan, archive completed classes, or permanently delete graduated clans."
        icon={Building2}
        actions={
          <button type="button" className="btn btn-outline btn-sm" onClick={loadClans} disabled={loading}>
            <RefreshCw size={14} className={loading ? "spin-icon" : ""} /> Refresh
          </button>
        }
      />

      <div className="filter-bar">
        <SearchBar
          value={search}
          onChange={setSearch}
          placeholder="Search clan name, department, year…"
          ariaLabel="Search clans"
          width={260}
        />
        <FilterDropdown
          label="Year"
          value={yearFilter}
          onChange={setYearFilter}
          placeholder="All Academic Years"
          options={uniqueYears}
        />
        <FilterDropdown
          label="Division"
          value={divisionFilter}
          onChange={setDivisionFilter}
          placeholder="All Divisions"
          options={uniqueDivisions.map((d) => ({ value: d, label: `Div ${d}` }))}
        />
        <FilterDropdown
          label="Status"
          value={statusFilter}
          onChange={setStatusFilter}
          placeholder="All Statuses"
          options={[
            { value: "active", label: "Active" },
            { value: "archived", label: "Archived" },
          ]}
        />
      </div>

      <SuccessNotification message={notice} onDismiss={() => setNotice(null)} />
      <ErrorState message={error} onRetry={loadClans} onDismiss={() => setError(null)} />

      <SectionCard>
        <DataTable
          loading={loading && clans.length === 0}
          rows={clans}
          rowKey="id"
          emptyMessage="No clans match the selected filters."
          columns={[
            {
              key: "name",
              label: "Clan Name",
              render: (c) => (
                <div>
                  <strong>{c.name}</strong>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    Owner: {c.owner_name}
                  </div>
                </div>
              ),
            },
            { key: "academic_year", label: "Academic Year" },
            { key: "department", label: "Department" },
            { key: "division", label: "Division", render: (c) => c.division || "—" },
            {
              key: "student_count",
              label: "Students",
              render: (c) => (
                <div>
                  <strong>{c.student_count}</strong>
                  {c.protected_student_count > 0 && (
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {c.protected_student_count} shared
                    </div>
                  )}
                </div>
              ),
            },
            { key: "courses_count", label: "Courses" },
            { key: "assignments_count", label: "Assignments" },
            { key: "practicals_count", label: "Practicals" },
            { key: "coding_tests_count", label: "Coding Tests" },
            { key: "submissions_count", label: "Submissions" },
            {
              key: "estimated_storage_mb",
              label: "Est. Storage",
              render: (c) => <strong>{c.estimated_storage_mb} MB</strong>,
            },
            {
              key: "status",
              label: "Status",
              render: (c) => (
                <span className={`badge ${c.status === "active" ? "badge-easy" : "badge-medium"}`}>
                  {c.status}
                </span>
              ),
            },
            {
              key: "actions",
              label: "Actions",
              render: (c) => (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={() => setViewingClanId(c.id)}
                    title="View and edit clan details"
                  >
                    <Eye size={13} /> View
                  </button>
                  {c.status !== "archived" && (
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => setArchiveTarget(c)}
                      title="Archive clan while preserving all student records"
                    >
                      <Archive size={13} /> Archive
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    style={{ color: "#991b1b", borderColor: "#fca5a5" }}
                    onClick={() => openDeleteWizard(c)}
                    title="Permanently delete this clan and its exclusive student records"
                  >
                    <Trash2 size={13} /> Permanently Delete
                  </button>
                </div>
              ),
            },
          ]}
        />
      </SectionCard>

      {/* Archive Clan Confirmation Modal */}
      {archiveTarget && (
        <ConfirmationModal
          title="Archive Clan"
          description={`Archive "${archiveTarget.name}"? Students will no longer see it in active lists, while all marks, submissions, and historical reports remain preserved.`}
          variant="warning"
          confirmLabel="Archive Clan"
          loading={archiving}
          onConfirm={handleArchiveConfirm}
          onCancel={() => setArchiveTarget(null)}
        />
      )}

      {/* Guided Permanent Clan Deletion Modal Wizard */}
      {deleteTarget && (
        <Modal
          title={`Permanently Delete Clan: ${deleteTarget.name}`}
          icon={<ShieldAlert size={18} color="#dc2626" />}
          onClose={() => !deleting && setDeleteTarget(null)}
          disableClose={deleting}
          maxWidth={760}
        >
          {/* Wizard Stepper */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 6 }}>
            {WIZARD_STEPS.map((s) => {
              const active = wizardStep === s.num;
              const done = wizardStep > s.num || (s.num === 5 && Boolean(deleteResult));
              return (
                <div
                  key={s.num}
                  className={`stepper-step ${active ? "active" : done ? "done" : ""}`}
                  style={{ cursor: "default", padding: "8px 10px" }}
                >
                  <span className="stepper-num">{done && !active ? "✓" : s.num}</span>
                  <span style={{ fontSize: 11.5 }}>{s.label}</span>
                </div>
              );
            })}
          </div>

          <ErrorState message={wizardError} onDismiss={() => setWizardError(null)} />

          {/* STEP 1: IMPACT PREVIEW */}
          {wizardStep === 1 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              {previewLoading ? (
                <LoadingSpinner label="Inspecting all dependent clan records and storage…" />
              ) : preview ? (
                <>
                  <div className="alert-banner error">
                    <div className="alert-banner-content">
                      <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                      <div>
                        <strong>You are about to permanently delete: {preview.clan.name}</strong>
                        <div style={{ fontSize: 12.5, marginTop: 2 }}>{preview.warning_message}</div>
                      </div>
                    </div>
                  </div>

                  <div className="stat-grid">
                    <StatCard
                      icon={Users}
                      label="Students in Clan"
                      value={preview.total_students}
                      hint={`${preview.exclusive_student_count} exclusive · ${preview.protected_student_count} protected in other active clans`}
                      color="#dc2626"
                    />
                    <StatCard
                      icon={HardDrive}
                      label="Est. Reclaimable Storage"
                      value={`${preview.estimated_reclaimable_mb} MB`}
                      hint={`${preview.counts.uploaded_attachments} attachments · ${preview.counts.submissions_total} submissions`}
                      color="#d97706"
                    />
                    <StatCard
                      icon={Archive}
                      label="Records to Remove"
                      value={
                        preview.counts.submissions_total +
                        preview.counts.assignment_records +
                        preview.counts.practical_records +
                        preview.counts.coding_test_attempts
                      }
                      hint={`Evaluations: ${preview.counts.evaluation_records} · XP: ${preview.counts.xp_records}`}
                      color="#7c3aed"
                    />
                  </div>

                  <div
                    style={{
                      padding: 12,
                      borderRadius: 8,
                      background: "var(--bg-app)",
                      border: "1px solid var(--border-light)",
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                      gap: 8,
                      fontSize: 12.5,
                    }}
                  >
                    <div>Course Memberships: <strong>{preview.counts.course_memberships}</strong></div>
                    <div>Coding Submissions: <strong>{preview.counts.coding_submissions}</strong></div>
                    <div>Assignment Submissions: <strong>{preview.counts.assignment_submissions}</strong></div>
                    <div>Practical Submissions: <strong>{preview.counts.practical_submissions}</strong></div>
                    <div>Coding Test Attempts: <strong>{preview.counts.coding_test_attempts}</strong></div>
                    <div>Mentor Conversations: <strong>{preview.counts.mentor_conversations}</strong></div>
                    <div>Proctoring Events: <strong>{preview.counts.proctoring_events}</strong></div>
                    <div>Leaderboard Seasons: <strong>{preview.counts.leaderboard_seasons}</strong></div>
                    <div>Shared Problems Preserved: <strong>{preview.shared_resources_preserved.shared_problems}</strong></div>
                  </div>

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <button type="button" className="btn btn-outline" onClick={() => setDeleteTarget(null)}>
                      Cancel
                    </button>
                    <button type="button" className="btn btn-primary" onClick={() => setWizardStep(2)}>
                      Next: Download Mandatory Reports <ArrowRight size={14} />
                    </button>
                  </div>
                </>
              ) : null}
            </div>
          )}

          {/* STEP 2: MANDATORY REPORT DOWNLOAD */}
          {wizardStep === 2 && preview && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div className="alert-banner warning">
                <div className="alert-banner-content">
                  <AlertTriangle size={18} style={{ flexShrink: 0 }} />
                  <span>{preview.report_download_notice}</span>
                </div>
              </div>

              <div
                style={{
                  padding: 16,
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
                  <div style={{ fontWeight: 700, fontSize: 14 }}>Download Complete Clan Academic Report</div>
                  <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                    Includes student names, roll numbers, marks, percentages, XP, analytics &amp; submission status.
                  </div>
                </div>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <select
                    className="form-select"
                    aria-label="Report format"
                    value={exportFormat}
                    onChange={(e) => setExportFormat(e.target.value)}
                  >
                    <option value="xlsx">Excel (.xlsx)</option>
                    <option value="csv">CSV (.csv)</option>
                    <option value="pdf">PDF (.pdf)</option>
                    <option value="docx">Word (.docx)</option>
                  </select>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={handleDownloadReport}
                    disabled={exporting}
                  >
                    <Download size={14} /> {exporting ? "Generating…" : "Download Report"}
                  </button>
                </div>
              </div>

              {exportInfo && (
                <div className="alert-banner success">
                  <div className="alert-banner-content">
                    <CheckCircle2 size={16} />
                    <span>
                      Report downloaded: <strong>{exportInfo.filename}</strong> · Ref: <code>{exportInfo.exportRef}</code>
                    </span>
                  </div>
                </div>
              )}

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <button type="button" className="btn btn-outline" onClick={() => setWizardStep(1)}>
                  <ArrowLeft size={14} /> Back
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!exportInfo?.exportRef}
                  onClick={() => setWizardStep(3)}
                >
                  Next: Verify Database Backup <ArrowRight size={14} />
                </button>
              </div>
            </div>
          )}

          {/* STEP 3: VERIFIED BACKUP */}
          {wizardStep === 3 && preview && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <p style={{ fontSize: 13.5, color: "var(--text-muted)", margin: 0 }}>
                Create and SHA-256 verify a fresh database backup before permanent clan deletion can unlock.
              </p>

              {backupError && <ErrorState message={backupError} onRetry={handleCreateBackup} />}

              {backup ? (
                <div className="alert-banner success">
                  <div className="alert-banner-content">
                    <ShieldCheck size={18} style={{ flexShrink: 0 }} />
                    <div>
                      <strong>Verified Backup Ready:</strong> <code>{backup.backup_id}</code> ({((backup.size_bytes || 0) / 1024).toFixed(1)} KB · SHA-256: <code>{String(backup.sha256 || "").slice(0, 16)}…</code>)
                      <div style={{ fontSize: 12, marginTop: 2 }}>
                        Created: {formatDate(backup.created_at, true)} · Valid until: {formatDate(backup.expires_at, true)}
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleCreateBackup}
                  disabled={backupLoading}
                  style={{ alignSelf: "flex-start" }}
                >
                  <ShieldCheck size={15} /> {backupLoading ? "Creating & Verifying Backup…" : "Create & Verify Backup"}
                </button>
              )}

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <button type="button" className="btn btn-outline" onClick={() => setWizardStep(2)}>
                  <ArrowLeft size={14} /> Back
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!backup?.verified}
                  onClick={() => setWizardStep(4)}
                >
                  Next: Final Confirmation <ArrowRight size={14} />
                </button>
              </div>
            </div>
          )}

          {/* STEP 4: FINAL CONFIRMATION */}
          {wizardStep === 4 && preview && backup?.verified && exportInfo?.exportRef && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div
                style={{
                  padding: 14,
                  borderRadius: 10,
                  background: "#fef2f2",
                  border: "1px solid #fca5a5",
                  fontSize: 13,
                  color: "#7f1d1d",
                }}
              >
                <strong>Final Deletion Summary for {preview.clan.name}:</strong>
                <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  <li><strong>{includeShared ? preview.total_students : preview.exclusive_student_count}</strong> student account(s) permanently deleted (teachers, admins &amp; shared Question Bank preserved).</li>
                  <li><strong>{preview.counts.submissions_total}</strong> submission(s) and <strong>{preview.counts.uploaded_attachments}</strong> attachment(s) removed (~{preview.estimated_reclaimable_mb} MB logical payload).</li>
                  <li>Report Export Ref: <code>{exportInfo.exportRef}</code></li>
                  <li>Verified Backup Ref: <code>{backup.backup_id}</code></li>
                </ul>
              </div>

              {preview.protected_student_count > 0 && (
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "#991b1b" }}>
                  <input
                    type="checkbox"
                    checked={includeShared}
                    onChange={(e) => setIncludeShared(e.target.checked)}
                  />
                  Also delete {preview.protected_student_count} student(s) enrolled in other active clans (not recommended)
                </label>
              )}

              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, fontWeight: 600, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={adminApproved}
                  onChange={(e) => setAdminApproved(e.target.checked)}
                />
                I confirm as Administrator that reports are downloaded, backup is verified, and I authorize permanent deletion.
              </label>

              <div>
                <label className="form-label" htmlFor="clan-delete-phrase" style={{ display: "block", marginBottom: 6 }}>
                  Type exact confirmation phrase: <code>{DELETE_PHRASE}</code>
                </label>
                <input
                  id="clan-delete-phrase"
                  className="form-input"
                  style={{ width: "100%", maxWidth: 340, fontFamily: "var(--font-mono)" }}
                  placeholder={DELETE_PHRASE}
                  value={confirmPhrase}
                  onChange={(e) => setConfirmPhrase(e.target.value)}
                  autoComplete="off"
                />
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <button type="button" className="btn btn-outline" onClick={() => setWizardStep(3)} disabled={deleting}>
                  <ArrowLeft size={14} /> Back
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={!canExecuteDelete}
                  onClick={handleExecuteDelete}
                >
                  <Trash2 size={14} /> {deleting ? "Deleting Clan…" : "Permanently Delete Entire Clan"}
                </button>
              </div>
            </div>
          )}

          {/* STEP 5: EXECUTION RESULT */}
          {wizardStep === 5 && deleteResult && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div className="alert-banner success">
                <div className="alert-banner-content">
                  <CheckCircle2 size={18} />
                  <div>
                    <strong>Permanent Clan Deletion Completed: {deleteResult.clan_name}</strong>
                    <div style={{ fontSize: 12, marginTop: 2 }}>
                      Completed: {formatDate(deleteResult.completed_at, true)} · Job #{deleteResult.job_id}
                    </div>
                  </div>
                </div>
              </div>

              <div className="stat-grid">
                <StatCard icon={Users} label="Students Deleted" value={deleteResult.student_accounts_deleted} hint={`${deleteResult.protected_students_skipped} shared protected`} color="#dc2626" />
                <StatCard icon={Archive} label="Academic Records Deleted" value={deleteResult.academic_records_deleted} hint={`${deleteResult.attachments_removed} attachments removed`} color="#7c3aed" />
                <StatCard icon={HardDrive} label="Logical Data Removed" value={`${deleteResult.storage_reclaimed_mb} MB`} hint="MySQL pages reusable internally" color="#d97706" />
              </div>

              <div style={{ fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
                <div><strong>Backup Ref:</strong> <code>{deleteResult.backup_id}</code></div>
                <div><strong>Academic Report Export Ref:</strong> <code>{deleteResult.report_export_ref}</code></div>
                <div style={{ marginTop: 4 }}>{deleteResult.storage_reclamation_note}</div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="button" className="btn btn-primary" onClick={() => setDeleteTarget(null)}>
                  Done
                </button>
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
